import requests
from urllib.parse import quote
import os

HS_SERVICE_KEY = os.environ.get("HS_SERVICE_KEY")

if not HS_SERVICE_KEY:
    raise Exception("HS SERVICE KEY is currently missing")

BASE_URL = "https://api.hubapi.com/crm/objects/2026-09/contacts/"
headers = {
    "Authorization": f"Bearer {HS_SERVICE_KEY}",
    "Content-Type": "application/json"
}
TIMEOUT = 10

def get_contact_id_by_email(email:str)->int|None:
    """
    This function will communicate with HubSpot via API to ensure an email is present within the
    HubSpot Contacts. If it's not present it will return None and if it is present it will return the HubSpot ID
    """
    try:
        url = f"{BASE_URL}{quote(email, safe="")}?idProperty=email"
        response = requests.get(url=url, headers=headers, timeout=TIMEOUT)
        if response.status_code == 200:
            body = response.json()
            return int(body['id'])
        return None
    except:
        return None

def update_contact(hubspot_id:int, properties:dict)->bool:
    """
    This function will interact with HubSpot via API interactions
    - HubSpot ID: Belongs to a contact and an ID is unique
    - properties: a dictionary where the property to update is the `key` & the value to set it to is the `value`
    if successful it will return True otherwise it will return False
    """
    try:
        url = f"{BASE_URL}{hubspot_id}"
        response = requests.patch(
            url=url,
            headers=headers,
            json={"properties": properties},
            timeout=TIMEOUT
        )
        return response.status_code == 200
    except:
        return False
