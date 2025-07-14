#region - Bibliotecas 

from flask import Flask, request, jsonify
import os
import re
import requests
import time
import google.generativeai as genai
from google.cloud import storage 
import firebase_admin
from firebase_admin import credentials, firestore
from dotenv import load_dotenv
load_dotenv()  
#endregion

#region - Variáveis de ambiente
my_api_key = os.environ.get("API_KEY")                        # Gemini - API_KEY
system_instruction = os.environ.get("SYSTEM_INSTRUCTIONS")
system_instruction_introducao = os.environ.get("SYSTEM_INSTRUCTIONS_INTRODUCAO")
url_base = os.environ.get("URL_BASE")                         # Z-API  - URL base da API 
token = os.environ.get("TOKEN")                               # Token de segurança da Conta Z-API
id_instancia = os.environ.get("ID_INSTANCIA")                 # ID da Instancia Z-API 
token_instancia = os.environ.get("TOKEN_INSTANCIA")           # Token da Instancia Z-API 
system_instruction = os.environ.get("SYSTEM_INSTRUCTIONS")
audio_bucket_name = os.environ.get("AUDIO_BUCKET_NAME")       # Google Cloud Storage - Nome do Bucket para armazenamento de AUDIOS
image_bucket_name = os.environ.get("IMAGE_BUCKET_NAME")       # Google Cloud Storage - Nome do Bucket para armazenamento de IMAGENS
path_credential = os.environ.get("PATH_FB_CREDENTIAL")        # Path para JSON contendo Google Firebase Admin SDK - Credencial acesso
path_audio_messages = os.environ.get("PATH_AUDIO_MESSAGES")   # Path para armazenamento de arquivos de audio
path_image_messages = os.environ.get("PATH_IMAGE_MESSAGES")   # Path para armazenamento de imagens
id_tel = os.environ.get("ID_TEL")                             # Número do WhatsApp do ChatBot

imagens_pendentes = {}
aguardando_confirmacao = {}
usuarios_autorizados = set()
usuarios_em_cadastro = set()        
#endregion

#region - Inicia modelos Google Generative AI
generation_config = {
  "temperature": 1,
  "top_p": 0.95,
  "top_k": 0,
  "max_output_tokens": 8192,
}
audio_generation_config = {
  "temperature": 1,
  "top_p": 0.95,
  "top_k": 0,
}
image_generation_config = {
  "temperature": 1,
  "top_p": 0.95,
  "top_k": 0,
}
safety_settings = [
  {
    "category": "HARM_CATEGORY_HARASSMENT",
    "threshold": "BLOCK_NONE"
  },
  {
    "category": "HARM_CATEGORY_HATE_SPEECH",
    "threshold": "BLOCK_NONE"
  },
  {
    "category": "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "threshold": "BLOCK_NONE"
  },
  {
    "category": "HARM_CATEGORY_DANGEROUS_CONTENT",
    "threshold": "BLOCK_NONE"
  },
]

model = genai.GenerativeModel(
        model_name="models/gemini-2.0-flash",
        generation_config=generation_config,
        system_instruction=system_instruction,
        safety_settings=safety_settings
    )

model_introducao = genai.GenerativeModel(
        model_name="models/gemini-2.0-flash",
        generation_config=generation_config,
        system_instruction=system_instruction_introducao,
        safety_settings=safety_settings
    )
genai.configure(api_key=my_api_key)
audio_model = genai.GenerativeModel(model_name="models/gemini-1.5-pro-latest",
        generation_config=audio_generation_config,
        safety_settings=safety_settings)
image_model = genai.GenerativeModel(model_name="models/gemini-1.5-pro-latest",
        generation_config=image_generation_config,
        safety_settings=safety_settings)
#endregion

#region - Inicializa o Firebase app (Gestão de Banco No-SQL ref. histórico de mensagens)
cred = credentials.Certificate(path_credential)             # Volume criado dentro do container, na console do Google Cloud Run
firebase_admin.initialize_app(cred)
db = firestore.client()
#endregion

app = Flask(__name__)

# Endpoint POST para recebimento de notificações da Z-API
@app.route(f"/instancia/{id_instancia}/receive", methods=["POST"])
def receive():   
    data = request.json    
    handled = False

   # Verifica se memsagem é destinada à instancia 
    if data.get("connectedPhone"):
        connectedPhone = data["connectedPhone"]                                
        id_tel = os.environ.get("ID_TEL") 
        if connectedPhone != id_tel:                
            return jsonify({"status": "Ok"}), 200  # Caso não seja destinado à instancia, retorna sem fazer nada.

    # Tratamento de mensagens recebidas
    if data.get("type") and data.get("phone"):         
        if data.get("type") != "ReceivedCallback": return jsonify({"status": "Ok"}), 200        
        
        tel = data.get("phone")       

        # Verifica se contato já existe na base de dados
        contact = exist_contact(tel)
        if contact == False:
            store_contact(tel)
            message_history = []
        else:
            message_history = get_menssages(tel)
                   

        # Tratamento de Mensagens de TEXTO 
        if data.get("text") and  data["text"].get("message"):
            body_message = data.get("text").get("message")  # Texto da mensagem digitada pelo usuário
            id_message = data.get("messageId")              # ID da mensagem digitada pelo usuário. Para uso em reações, encaminhamentos, etc

            # Salva mensagem em banco NO-SQL. 
            role = "user"                                   # role=user => mensagem enviada pelo usuário            
            store_message(tel, role, body_message, id_message)                
            handled = True   

            # Tratamento de Mensagens de IMAGEM 

        if data.get("image") and data["image"].get("imageUrl"):
            image_url = data["image"].get("imageUrl")  # URL da imagem recebida
            mime_type = data["image"].get("mimeType")
            id_message = data.get("messageId")

            image_response = requests.get(image_url)
            if image_response.status_code == 200:
                image_data = image_response.content
                # Chama a função para salvar a imagem no Google Cloud Storage
                file_name = store_image(image_data, tel, mime_type)
                if file_name:
                   # 🔥 Salva no cache de imagens pendentes
                    imagens_pendentes[tel] = file_name
                    print(f"Imagem {file_name} salva com sucesso no Cloud Storage.")

                
                    body_message = "[Imagem recebida]"
                    handled = True

                    if contact is False:
                        store_contact(tel)
                        role = "user"
                        store_message(tel, role, body_message, id_message)


                else:
                    print("Falha ao salvar a imagem.") 
            else:
                print(f"Erro ao baixar a imagem. Status code: {image_response.status_code}")



        # Tratamento de Mensagens de AUDIO
        if data.get("audio") and  data["audio"].get("audioUrl"):
            url_media = data.get("audio").get("audioUrl")                                                   
            mime_type = data.get("audio").get("mimeType")  
            id_message = data.get("messageId")
            handled = True 

            media = download_media(url_media, tel)                      # Efetua o download do arquivo de audio
            if media:
                file_name = store_audio(media, tel, mime_type)          # Salva audio em bucket do Google Cloud Storage 
                if file_name:                                        
                    try:               
                        # Realiza a transcrição de Audio para Texto (Speech-to-Text) utilizando Google Gemini / multimodal prompt   
                        path_media = f"/{path_audio_messages}/{file_name}"     
                        audio_media = genai.upload_file(path=path_media, mime_type=mime_type)  
                        audio_analysis = audio_model.generate_content(["Transcreva este audio", audio_media])  
                        audio_transcript = audio_analysis.text  
                        
                        # Salva mensagem em banco NO-SQL. 
                        role = "user"                                   # role=user => mensagem enviada pelo usuário
                        body_message = audio_transcript
                        store_message(tel, role, body_message, id_message)                            
                    except Exception as e:
                        response = "Opa, algo deu errado e não consegui analisar sua mensagem de áudio."
                        send_message = send_text_message(tel, response)
                        if send_message:
                            role = "model"                                  # role=model => mensagem enviada pela IA
                            store_message(tel, role, response, id_message)              # Salva mensagem em banco NO-SQL. 
                        insert_internal_error("audio_analysis", f"Exception - {e}", tel)    
                        return jsonify({"status": "Ok"}), 200   

        # Verifica se usuário deseja encerrar ou reativar o serviço
        if body_message.upper() == "PARAR MENSAGENS":
            contact_update_status(tel, "Inativos")
            treated_response = "Ok, *não iremos lhe enviar novas mensagens*. Caso tenha solicitado por engano, digite a palavra *ATIVAR CADASTRO*."
            send_message = send_text_message(tel, treated_response)     # Envia resposta de volta para o usuário através da Z-API                
            if send_message:
                role = "model"                                          # role=model => mensagem enviada pela IA
                store_message(tel, role, treated_response, id_message)              # Salva mensagem em banco NO-SQL. 
            return
        elif body_message.upper() == "ATIVAR CADASTRO":
            contact_update_status(tel, "Ativos")
            treated_response = "Ok, *cadastro ATIVADO*."
            send_message = send_text_message(tel, treated_response)     # Envia resposta de volta para o usuário através da Z-API                
            if send_message:
                role = "model"                                          # role=model => mensagem enviada pela IA
                store_message(tel, role, treated_response, id_message)              # Salva mensagem em banco NO-SQL. 
            return
        


        condicao = get_condicao_atual(tel)

        if condicao == "":
            chat = model.start_chat(history=message_history) 
            chat.send_message(body_message)
            response = chat.last.text # 

        else:
            convo = model_introducao.start_chat(history=message_history)
            convo.send_message(body_message) 
            response = convo.last.text # 



        

        # Verifica se existem instruções ou comandos enviados pela IA e faz a devida separação da mensagem
        treated_response, instruction = response_treatment(response)   
        treated_response = limpar_resposta(treated_response) 

            

        # Envia resposta para o usuário através da Z-API                
        send_message = send_text_message(tel, treated_response)     
        if send_message:
            role = "model"                                          # role=model => mensagem enviada pela IA
            store_message(tel, role, treated_response, id_message)              # Salva mensagem em banco NO-SQL. 

        # Caso exista alguma instrução, analisa a mesma e dá o tratamento devido    
        if instruction != "":                                       
            handle_instruction(instruction, tel)

      
             
         
    # Salva notificação não analisada
    if handled == False:    
        untreated_notification(data)    # Salva notificação não analisada- Atenção!!! Somente em ambiente de Desenvolvimento para eventuais análises. Desabilitar em ambiente de Produção    
    
    return jsonify({"status": "Ok"}), 200

# Endpoint POST para recebimento de notificações sobre eventuais desconexões da instância
@app.route(f"/instancia/{id_instancia}/disconnected", methods=["POST"])
def disconnected():   
    data = request.json    
    disconnected_notifications(data)       
    return jsonify({"status": "Ok"}), 200

# . Envia mensagem de texto para a Z-API
def send_text_message(tel, text_response):       
    
    url = f"{url_base}/instances/{id_instancia}/token/{token_instancia}/send-text"    

    headers = {
        'Client-Token': token,
        'Content-Type': 'application/json'
    }

    data = {
        "phone": tel,
        "message": text_response        
    }

    response = requests.post(url, headers=headers, json=data)

    if response.status_code == 200:
        json_response = response.json()
        if json_response.get("messageId"):            
            return True  # Indica sucesso
    else:
        return False  # Indica falha        

# . Realiza o Download de midia (audio/video) 
def download_media(url_media, tel):        
    try:
        response = requests.get(url_media, stream=True)
        response.raise_for_status()          
        return response.content
    except requests.exceptions.RequestException as e:
        error_message = f"Erro ao baixar o arquivo de áudio: {e}"
        insert_internal_error("download_media", error_message, tel)
        return False
    except Exception as e:
        error_message = f"Erro ao salvar no Cloud Storage: {e}"
        insert_internal_error("download_media", error_message, tel)
        return False
    
# . Salva Audio em Bucket do Google Cloud Storage e retorna seu nome
def store_audio(media, tel, mime_type):
    storage_client = storage.Client()           
    bucket = storage_client.bucket(audio_bucket_name)         # Bucket em que será salvo a midia

    if "audio/aac" in mime_type:
        extension = "aac"
    if "audio/amr" in mime_type:
        extension = "amr"
    if "audio/mpeg" in mime_type: 
        extension = "mp3"
    if "audio/mp4" in mime_type:
        extension = "m4a"        
    if "audio/ogg" in mime_type:
        extension = "ogg"        

    file_name = f"{tel}_{int(time.time())}.{extension}"         # Nome do arquivo a ser salvo (concatena número do telefone + timestamp)
    blob = bucket.blob(file_name)               
    try:
        blob.upload_from_string(media, content_type=mime_type)  # Realiza o Upload do arquivo para o Cloud Storage      
        return file_name        
    except Exception as e:
        error_message = f"Erro ao tentar salvar Áudio no Bucket da Google Cloud Storage. Detalhes: {e}"
        insert_internal_error("store_audio", error_message, tel)
        return False


def store_image_path(tel, image_id, file_name):

    try:
        db = firestore.Client()
        doc_ref = db.collection("messages").document(image_id) 

        image_data = {
            "phone": tel,
            "image_id": image_id,
            "image_url": f"https://storage.googleapis.com/irara_files/{file_name}",  # URL da imagem
            "timestamp": firestore.SERVER_TIMESTAMP,  # Marca de tempo do Firestore
        }

        doc_ref.set(image_data)

        print(f"Imagem {file_name} registrada no Firestore com sucesso.")
        return True
    except Exception as e:
        print(f"Erro ao salvar a imagem no Firestore: {e}")
        return False


# Salva Imagem em Bucket do Google Cloud Storage e retorna seu nome
def store_image(media, tel, mime_type):
    storage_client = storage.Client()           
    bucket = storage_client.bucket(image_bucket_name)           # Bucket em que será salvo a midia
    
    if mime_type == "image/jpeg":
        extension = "jpeg"
    elif mime_type == "image/png":
        extension = "png"
    elif mime_type == "image/webp":
        extension = "webp"

    file_name = f"{tel}_{int(time.time())}.{extension}"             # Nome do arquivo a ser salvo (concatena número do telefone + timestamp)
    blob = bucket.blob(file_name)               
    try:
        blob.upload_from_string(media, content_type=mime_type)    # Realiza o Upload do arquivo para o Cloud Storage      
        return file_name        
    except Exception as e:
        error_message = f"Erro ao tentar salvar IMAGEM no Bucket da Google Cloud Storage. Detalhes: {e}"
        insert_internal_error("store_image", error_message, tel)
        return False

# . Salva mensagem em banco No-SQL para recuperação de histórico de conversa
def store_message(tel, role, message, id_message):
    try:
        doc_ref = db.collection(f"message_history_{tel}").document()
        doc_ref.set({
            "timestamp": int(time.time()),
            "role": role,
            "parts": [message],
            "messageId": id_message,
        })    
    except Exception as e:
        print(f"Erro ao salvar mensagem no Firebase/FireStore. Detalhes: {e}")
        return False
   
# . Obtem histórico de mensagens do telefone, a partir de Banco No-SQL hospedado na Google Cloud FireStore/Firebase
def get_menssages(tel):
    mensagens_ref = db.collection(f"message_history_{tel}").order_by("timestamp")
    mensagens = mensagens_ref.stream()

    # Lista para armazenar as mensagens formatadas
    messages_array = []

    for mensagem in mensagens:
        message_dict = mensagem.to_dict()
        # Cria o formato desejado para cada mensagem
        formatted_message = {
            "role": message_dict["role"],
            "parts": message_dict["parts"]
        }
        messages_array.append(formatted_message)

    return messages_array

# . Salvar notificações da Z-API recebidas e não analisada 
def untreated_notification(doc):
    doc_ref = db.collection("notifications").document()
    doc_ref.set(doc)

# . Verifica se contato existe
def exist_contact(tel):
    response = False
    docs = db.collection("contacts").where("Telefone", "==", tel).stream()
    for doc in docs:
        response = True
    return response    

# -> Salva contato
def store_contact(tel):    
    doc_ref = db.collection("contacts").document(tel)  # usar o número como ID do doc
    doc_ref.set({
        "Telefone": tel,
        "Nome": "",
        "Tipo_Contato": "Ativos",
        "timestamp": int(time.time()),
        "condicao_atual": ""  # <-- campo novo aqui
    })

# -> Atualiza Contato
def update_contact(tel, nome, area, numero_oab):
    doc_ref = db.collection("contacts").where("Telefone", "==", tel).get()

    if doc_ref:
        print("[DEBUG] Documento encontrado, atualizando...")

        new_doc = {'Nome': nome, 'Area': area, 'numero_oab': numero_oab}

        doc_ref[0].reference.update(new_doc)
    else:
        print("[DEBUG] Nenhum contato encontrado para atualizar.")


# -> Verifica se existem instruções ou comandos enviados pela IA e faz a devida separação da mensagem
def response_treatment(message: str):
    treatad_message = message
    instruction = ""
    
    instruction_position = message.find("#Ouvidoria")    
    end_instruction_position = message.find("#End")  

    if instruction_position != -1:
        instruction = message[instruction_position:end_instruction_position]                

    return treatad_message, instruction

# -> Analisa instrução e dá o devido tratamento
# -> Para acréscimos de novas instruções devem ser implementados ajustes no Prompt e no código
def handle_instruction(instruction: str, tel):
    def get_detail(details, index):
        try:
            return details[index].strip()
        except IndexError:
            return ""
        
    details = instruction.split("#")
    instruction_type = details[2]
   

    for i, val in enumerate(details):
        print(f"details[{i}]: {val}")
    # Instrução referente a Registro de Chamados
    if instruction_type == "NewRequest":
        try:            
            colection = "requests"
            timestamp = int(time.time())
            protocolo_id = f"{tel}_{timestamp}"

    
            nome = (details[3] if len(details) > 2 else "sem nome")
            nascimento = details[4] if len(details) > 3 else ""
            cidade = details[5] if len(details) > 4 else ""
            area = details[6] if len(details) > 5 else ""
            numero = details[7] if len(details) > 6 else ""
            descricao = details[8] if len(details) > 7 else ""
            imagem = imagens_pendentes.pop(tel, "sem imagem")
        

            data = {
                "id": protocolo_id,
                "nome": nome,               
                "tel": tel,
                "nascimento": nascimento,
                "cidade": cidade,
                "area": area,
                "numero_oab": numero,
                "descricao": descricao,
                "imagem": imagem,
                "status": "EM ANÁLISE",
                "timestamp": timestamp                
        }  

            insert_request(colection, data)      
            print(f"[DEBUG] Nome extraído: '{nome}'")
            update_contact(tel, nome, area, numero)
            print(f"[DEBUG] Nome extraído: '{nome}'")
            mensagem_protocolo = f"Sua solicitação foi registrada com sucesso! Seu protocolo é: {protocolo_id}"
            send_text_message(tel, mensagem_protocolo)
            resetar_condicao_usuario(tel)
            
           
        except Exception as e:
            insert_internal_error("requests", e, tel)        
    else:
        insert_internal_error("requests", f"Instrução desconhecida - {instruction}", tel)
        
# . Insere Chamado em Banco de Dados
def insert_request(colection, data):
    doc_ref = db.collection(colection).document()
    doc_ref.set(data)

# . Insere eventuais registros de erro em banco NoSQL
def insert_internal_error(operation, error_message, tel):
    data ={
        "tel": tel,
        "operation": operation,
        "error": error_message,
        "timestamp": int(time.time()),
    }
    doc_ref = db.collection("internal_error").document()
    doc_ref.set(data)

# . Inativar Cadastro
def contact_update_status(tel, new_status):
    doc_ref = db.collection("contacts").where("Telefone", "==", tel).get()    
    new_doc = {'Tipo_Contato': new_status}  
    if doc_ref:
        doc_ref[0].reference.update(new_doc)

# . Salvar notificações da Z-API sobre eventuais desconexões do aparelho ou instancia
def disconnected_notifications(doc):
    doc_ref = db.collection("disconnected_notifications").document()
    doc_ref.set(doc)

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))


def limpar_resposta(texto):
    # Remove espaços/tabulações múltiplos DENTRO das linhas, sem afetar \n
    linhas = texto.splitlines()
    linhas_limpas = [re.sub(r'[ \t]+', ' ', linha).strip() for linha in linhas]
    
    # Rejunta as linhas com \n, preservando quebras
    return '\n'.join(linhas_limpas).strip()                       # Remove espaços e \n no início/fim







def get_condicao_atual(tel):
    doc_ref = db.collection("contacts").document(tel)
    doc = doc_ref.get()
    if doc.exists:
        return doc.to_dict().get("condicao_atual", "")
    return ""


def set_condicao_atual(tel, condicao):
    doc_ref = db.collection("contacts").document(tel)
    doc_ref.update({"condicao_atual": condicao})


def verificar_cadastro_completo(tel):
    doc = db.collection("contacts").document(tel).get()
    if doc.exists:
        dados = doc.to_dict()
        obrigatorios = ["Nome", "Nascimento", "Cidade", "Area", "Descricao"]
        return all(dados.get(campo) for campo in obrigatorios)
    return False

def resetar_condicao_usuario(tel):
    contatos = db.collection("contacts").where("Telefone", "==", tel).get()
    for contato in contatos:
        contato.reference.update({
            "condicao_atual": "teste"
        })