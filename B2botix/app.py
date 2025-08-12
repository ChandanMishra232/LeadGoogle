import asyncio
import requests
import re
import aiohttp
from flask import Flask, request, jsonify
import google.generativeai as genai
from os import getenv


app = Flask(__name__)

MAPS_API_KEY = getenv("MAPS_API_KEY")
GENAI_API_KEY = getenv("GENAI_API_KEY")

try:
    genai.configure(api_key=GENAI_API_KEY)
    model = genai.GenerativeModel('gemini-1.5-flash')
except Exception as e:
    print(f"Error configuring Gemini API: {e}")
    model = None

async def generate_pitch(lead_info, product_info):
    if not model:
        return "Gemini API not configured. Pitch generation skipped."
    
    company_name = lead_info.get("CompanyName", "your company")
    business_type = lead_info.get("BusinessType", "your industry")

    prompt = f"""
    Generate a short, professional, and compelling B2B sales email pitch.

    **My Product/Service:**
    {product_info}

    **Target Company:**
    - Name: {company_name}
    - Industry: {business_type}

    **Instructions:**
    1.  Keep the email concise (under 150 words).
    2.  Start with a hook that acknowledges the company's industry.
    3.  Clearly state how my product/service can benefit their specific type of business.
    4.  End with a clear call to action (e.g., a brief call or demo).
    5.  Do not use placeholders like "[Your Name]". The email should be ready to send.
    6.  The tone should be professional yet approachable.
    """
    try:
        response = await model.generate_content_async(prompt)
        return response.text.strip()
    except Exception as e:
        print(f"Error generating pitch for {company_name}: {e}")
        return "Could not generate pitch due to an API error."

async def extract_emails_from_website(session, url):
    if not url or not isinstance(url, str) or not url.startswith(('http', 'https')):
        return []
    try:
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'}
        async with session.get(url, timeout=10, headers=headers, ssl=False) as response:
            if response.status != 200:
                return []
            html = await response.text()
            email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
            potential_emails = re.findall(email_pattern, html)
            
            valid_emails = {email for email in potential_emails if not any(ext in email.lower() for ext in ['.png', '.jpg', '.gif', '.svg', '.js', '.css']) and len(email) < 60}
            return list(valid_emails)
    except Exception as e:
        print(f"Error extracting emails from {url}: {e}")
        return []

async def fetch_leads(industry, location, product_info):
    base_url = "https://maps.googleapis.com/maps/api/place/textsearch/json"
    query = f"{industry} in {location}"
    params = {"query": query, "key": MAPS_API_KEY}
    
    response = requests.get(base_url, params=params)
    response.raise_for_status()
    places = response.json().get("results", [])

    leads = []
    async with aiohttp.ClientSession() as session:
        tasks = []
        for place in places[:10]:
            place_id = place.get("place_id")
            if not place_id:
                continue
            
            details_url = "https://maps.googleapis.com/maps/api/place/details/json"
            details_params = {
                "place_id": place_id,
                "fields": "name,formatted_address,website,formatted_phone_number,business_status,opening_hours",
                "key": MAPS_API_KEY
            }
            details_resp = requests.get(details_url, params=details_params)
            details = details_resp.json().get("result", {})
            
            lead_data = {
                'CompanyName': details.get("name"),
                'Address': details.get("formatted_address"),
                'Website': details.get("website", ""),
                'PhoneNumber': details.get("formatted_phone_number", ""),
                'BusinessType': industry,
                'BusinessStatus': details.get('business_status', 'UNKNOWN'),
                'OpeningHours': ", ".join(details.get("opening_hours", {}).get("weekday_text", [])),
            }
            
            email_task = asyncio.create_task(extract_emails_from_website(session, lead_data['Website']))
            tasks.append({'data': lead_data, 'email_task': email_task})

        for task_info in tasks:
            emails = await task_info['email_task']
            
            final_lead = task_info['data']
            final_lead['Emails'] = ", ".join(emails) if emails else "Not Found"
            leads.append(final_lead)
            
    return leads

@app.route("/generate", methods=["POST"])
def generate_leads_endpoint():
    if not request.is_json:
        return jsonify({"error": "Request must be a JSON"}), 400

    data = request.get_json()
    industry = data.get("industry")
    location = data.get("location")
    product_info = data.get("product_info")

    if not all([industry, location, product_info]):
        return jsonify({"error": "Missing required fields: 'industry', 'location', and 'product_info'"}), 400

    if not model:
        return jsonify({"error": "Server is not configured with Gemini API key."}), 503

    try:
        leads_result = asyncio.run(fetch_leads(industry, location, product_info))
        return jsonify({"leads": leads_result})
    except Exception as e:
        print(f"A critical error occurred: {e}")
        return jsonify({"error": "Failed to generate leads", "details": str(e)}), 500

if __name__ == "__main__":
    app.run(debug=True, host='0.0.0.0', port=5000)