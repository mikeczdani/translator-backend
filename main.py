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
    "http://localhost:5173",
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
        raise ValueError("Egy vagy több Azure környezeti változó hiányzik (ENDPOINT is kell).")

    blob_service_client = BlobServiceClient.from_connection_string(storage_connection_string)
    
    translator_credential = AzureKeyCredential(translator_key)
    translator_client = TextTranslationClient(
        endpoint=translator_endpoint,
        credential=translator_credential,
        region=translator_region
    )
    
    STORAGE_CONTAINER_NAME = "translated-files"

except Exception as e:
    print(f"Hiba az Azure kliensek inicializálásakor: {e}")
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
        print("HIBA: Azure szolgáltatások nincsenek konfigurálva.")
        raise HTTPException(status_code=500, detail="Azure szolgáltatások nincsenek konfigurálva.")

    try:
        source_content_bytes = await file.read()
        source_content = source_content_bytes.decode('utf-8')
    except Exception as e:
        print(f"HIBA a fájl olvasásakor: {e}")
        raise HTTPException(status_code=400, detail=f"Nem sikerült beolvasni a fájlt: {e}")

    try:
        response = translator_client.translate(
            body=[{"text": source_content}],
            to_language=[targetLanguage]
        )
        
        if not response or not response[0].translations:
            raise Exception("A fordítási szolgáltatás nem adott vissza eredményt.")
            
        translated_text = response[0].translations[0].text
        
    except HttpResponseError as e:
        print(f"HIBA (Azure Translator): {e}")
        raise HTTPException(status_code=500, detail=f"Azure Translator hiba: {e.message}")
    except Exception as e:
        print(f"HIBA (Fordítás): {e}")
        raise HTTPException(status_code=500, detail=f"Fordítási hiba: {str(e)}")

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
        print(f"HIBA (Blob Storage feltöltés): {e}")
        raise HTTPException(status_code=500, detail=f"Azure Blob Storage feltöltési hiba: {str(e)}")

    return {
        "message": "Fájl sikeresen lefordítva és feltöltve.",
        "fileName": unique_filename,
        "url": blob_url,
        "targetLanguage": targetLanguage,
        "description": description
    }


@app.get("/api/get-translated-files")
async def get_translated_files():
    if not blob_service_client:
        print("HIBA: Azure Storage nincs konfigurálva.")
        raise HTTPException(status_code=500, detail="Azure Storage nincs konfigurálva.")
        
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
        print(f"HIBA (Fájlok listázása): {e}")
        raise HTTPException(status_code=500, detail=f"Hiba a fájlok listázásakor: {str(e)}")
        
    return file_list