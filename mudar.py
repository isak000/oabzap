import requests

url = "https://api.z-api.io/instances/3DE80EC9DFBEE00F0BAA0A1EFCACDE10/token/CD7B20F5539A0EF4988DEAE1/profile-picture"

headers = {
    "Client-Token": "F7f44313a1369409c9fea46bb16125228S",  # Substitua por seu token de segurança
    "Content-Type": "application/json"  # Dizemos que o corpo da requisição está em formato JSON
}

data = {
    "value": "https://storage.googleapis.com/oab_images/WhatsApp%20Image%202025-04-16%20at%2009.10.23.jpeg"  # Substitua por uma URL de imagem válida
}

# Faz a requisição PUT para o endpoint com os headers e corpo definidos
response = requests.put(url, headers=headers, json=data)
if response.status_code == 200:
    print("Foto de perfil atualizada com sucesso!")
    print(response.json())  # Exibe a resposta que a Z-API retorna
else:
    print(f"Erro ao atualizar a foto de perfil. Código de status: {response.status_code}")
    print(response.text)  # Exibe detalhes do erro