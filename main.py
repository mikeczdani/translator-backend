import os
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from azure.storage.blob import BlobServiceClient
from azure.ai.translation.text import TextTranslationClient
from azure.core.credentials import AzureKeyCredential
from azure.core.exceptions import HttpResponseError
import uuid

load_dotenv()

app = FastAPI()

origins = [
    "http://localhost:3000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

try:
    storage_connection_string = os.getenv("AZURE_STORAGE_CONNECTION_STRING")
    translator_key = os.getenv("AZURE_TRANSLATOR_KEY")
    translator_region = os.getenv("AZURE_TRANSLATOR_REGION")
    translator_endpoint = os.getenv("AZURE_TRANSLATOR_ENDPOINT")

    if not all([storage_connection_string, translator_key, translator_region, translator_endpoint]):
        raise ValueError("One or more Azure environment variables are missing (ENDPOINT is also required).")

    blob_service_client = BlobServiceClient.from_connection_string(storage_connection_string)
    
    translator_credential = AzureKeyCredential(translator_key)
    translator_client = TextTranslationClient(
        endpoint=translator_endpoint,
        credential=translator_credential,
        region=translator_region
    )
    
    STORAGE_CONTAINER_NAME = "translated-files"

except Exception as e:
    print(f"Error initializing Azure clients: {e}")
    blob_service_client = None
    translator_client = None


@app.get("/api/health")
def health_check():
    return {"status": "ok", "message": "FastAPI backend is running!"}


@app.post("/api/translate-and-upload")
async def translate_and_upload(
    file: UploadFile = File(...),
    fileName: str = Form(...),
    targetLanguage: str = Form(...),
    description: str = Form(""),
):
    if not blob_service_client or not translator_client:
        print("ERROR: Azure services are not configured.")
        raise HTTPException(status_code=500, detail="Azure services are not configured.")

    try:
        source_content_bytes = await file.read()
        source_content = source_content_bytes.decode('utf-8')
    except Exception as e:
        print(f"ERROR reading file: {e}")
        raise HTTPException(status_code=400, detail=f"Failed to read the file: {e}")

    try:
        response = translator_client.translate(
            body=[{"text": source_content}],
            to_language=[targetLanguage]
        )

        if not response or not response[0].translations:
            raise Exception("The translation service did not return a result.")

        translated_text = response[0].translations[0].text
        
    except HttpResponseError as e:
        print(f"ERROR (Azure Translator): {e}")
        raise HTTPException(status_code=500, detail=f"Azure Translator error: {e.message}")
    except Exception as e:
        print(f"ERROR (Translation): {e}")
        raise HTTPException(status_code=500, detail=f"Translation error: {str(e)}")

    try:
        unique_filename = f"{fileName}_{targetLanguage.lower()}_{uuid.uuid4().hex[:6]}.txt"
        
        blob_client = blob_service_client.get_blob_client(
            container=STORAGE_CONTAINER_NAME, 
            blob=unique_filename
        )
        
        file_metadata = {
            "description": description or "No description",
            "language": targetLanguage
        }
        
        blob_client.upload_blob(
            translated_text.encode('utf-8'), 
            overwrite=True,
            metadata=file_metadata
        )
        
        blob_url = blob_client.url

    except Exception as e:
        print(f"ERROR (Blob Storage upload): {e}")
        raise HTTPException(status_code=500, detail=f"Azure Blob Storage upload error: {str(e)}")

    return {
        "message": "File successfully translated and uploaded.",
        "fileName": unique_filename,
        "url": blob_url,
        "targetLanguage": targetLanguage,
        "description": description
    }


@app.get("/api/get-translated-files")
async def get_translated_files():
    if not blob_service_client:
        print("ERROR: Azure Storage is not configured.")
        raise HTTPException(status_code=500, detail="Azure Storage is not configured.")

    file_list = []
    try:
        container_client = blob_service_client.get_container_client(STORAGE_CONTAINER_NAME)
        blob_list = container_client.list_blobs(include=["metadata"])
        
        for blob in blob_list:
            file_list.append({
                "id": blob.name,
                "name": blob.name,
                "description": blob.metadata.get("description", "No description") if blob.metadata else "No description",
                "language": blob.metadata.get("language", "N/A") if blob.metadata else "N/A",
                "timestamp": blob.last_modified.strftime('%Y-%m-%d %H:%M')
            })
            
    except Exception as e:
        print(f"ERROR (Listing files): {e}")
        raise HTTPException(status_code=500, detail=f"Error listing files: {str(e)}")

    return file_list