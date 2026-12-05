import base64
import json
import os
import sqlite3
import uuid
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

import pandas as pd
import requests
import streamlit as st
import plotly.express as px
import folium
from streamlit_folium import st_folium
from google import genai
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle


# ============================================================
# TRAVEL PLANNER
# ============================================================

st.set_page_config(
    page_title="Travel Planner",
    page_icon="✈️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ---------------- ILLUSTRATED ANIMATED TRAVEL BACKGROUND ----------------
# Keep travel_background.png in the same folder as this app.py.
BACKGROUND_PATH = Path(__file__).resolve().parent / "travel_background.png"
_background_css = "background-image: linear-gradient(120deg, #c8edff, #e5f8f4);"
if BACKGROUND_PATH.exists():
    _background_b64 = base64.b64encode(BACKGROUND_PATH.read_bytes()).decode("utf-8")
    _background_css = (
        'background-image: linear-gradient(rgba(255,255,255,.10), rgba(255,255,255,.10)), '
        'url("data:image/png;base64,' + _background_b64 + '");'
    )

st.markdown(f"""
<style>
.stApp {{
    {_background_css}
    background-size: cover;
    background-position: center center;
    background-repeat: no-repeat;
    background-attachment: fixed;
    animation: sceneryDrift 34s ease-in-out infinite alternate;
    color: #20334d;
}}
@keyframes sceneryDrift {{
    from {{ background-position: 48% 49%; }}
    to   {{ background-position: 52% 51%; }}
}}
/* A small animated plane and drifting clouds add motion over the supplied artwork. */
.travel-scene {{
    position: fixed; inset: 0; z-index: 4; pointer-events: none; overflow: hidden;
}}
.travel-plane {{
    position: absolute; top: 8%; left: -8%; font-size: 34px;
    opacity: .88; filter: drop-shadow(0 3px 4px rgba(25,70,120,.25));
    animation: planeFlight 38s linear infinite;
}}
@keyframes planeFlight {{
    0% {{ transform: translate3d(0, 0, 0) rotate(-7deg); }}
    45% {{ transform: translate3d(55vw, -15px, 0) rotate(0deg); }}
    100% {{ transform: translate3d(120vw, 8px, 0) rotate(-5deg); }}
}}
.travel-cloud {{ position: absolute; font-size: 35px; opacity: .52; }}
.cloud-one {{ top: 19%; left: -10%; animation: cloudDrift 52s linear infinite; }}
.cloud-two {{ top: 34%; left: -14%; font-size: 27px; animation: cloudDrift 67s linear infinite 9s; }}
@keyframes cloudDrift {{ from {{ transform: translateX(0); }} to {{ transform: translateX(125vw); }} }}
/* The artwork stays behind the app; a light glass panel keeps every label readable. */
[data-testid="stAppViewContainer"], [data-testid="stMain"] {{ background: transparent; }}
[data-testid="stHeader"] {{ background: rgba(214,239,252,.18); }}
[data-testid="stMainBlockContainer"] {{
    background: rgba(220,239,250,.88);
    border: 1px solid rgba(255,255,255,.52);
    border-radius: 24px;
    padding: 1.35rem 1.6rem 2.2rem;
    margin-top: 1rem;
    margin-bottom: 2rem;
    backdrop-filter: blur(4px);
    -webkit-backdrop-filter: blur(4px);
    box-shadow: 0 12px 38px rgba(31,73,110,.16);
}}
div[data-testid="stVerticalBlockBorderWrapper"] {{
    background: rgba(232,245,252,.94);
    border: 1px solid rgba(255,255,255,.62);
    border-radius: 18px;
    backdrop-filter: blur(4px);
    -webkit-backdrop-filter: blur(4px);
    box-shadow: 0 8px 28px rgba(31,73,110,.10);
}}
section[data-testid="stSidebar"] {{ background: rgba(225,242,251,.96); backdrop-filter: blur(10px); }}
[data-testid="stTabs"] [data-baseweb="tab-list"] {{
    background: rgba(232,245,252,.94);
    border-radius: 14px;
    padding: .35rem;
    gap: .25rem;
}}
[data-testid="stTabs"] [data-baseweb="tab"] {{ border-radius: 10px; }}
[data-testid="stAlert"] {{ background: rgba(222,241,252,.86); }}
[data-testid="stMetric"] {{
    background: rgba(222,241,252,.86);
    border: 1px solid #e2edf7;
    border-radius: 15px;
    padding: .8rem 1rem;
}}
input, textarea, [data-baseweb="select"] > div {{ background-color: #fff !important; }}
h1, h2, h3, p, label, [data-testid="stMarkdownContainer"] {{ color: #20334d; }}
@media (prefers-reduced-motion: reduce) {{
    .stApp, .travel-plane, .travel-cloud {{ animation: none !important; }}
}}
</style>
<div class="travel-scene" aria-hidden="true">
  <div class="travel-plane">✈️</div>
  <div class="travel-cloud cloud-one">☁️</div>
  <div class="travel-cloud cloud-two">☁️</div>
</div>
""", unsafe_allow_html=True)

DB_FILE = "travel_history.db"


# ------------------------- DATABASE -------------------------
def init_db():
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS trips (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                destination TEXT NOT NULL,
                start_location TEXT,
                start_date TEXT,
                days INTEGER,
                travellers INTEGER,
                budget INTEGER,
                plan_json TEXT NOT NULL
            )
        """)


def save_trip(meta, plan):
    with sqlite3.connect(DB_FILE) as conn:
        conn.execute(
            """INSERT INTO trips
            (created_at, destination, start_location, start_date, days,
             travellers, budget, plan_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                date.today().isoformat(),
                meta["destination"],
                meta["start_location"],
                meta["start_date"],
                meta["days"],
                meta["travellers"],
                meta["budget"],
                json.dumps(plan),
            ),
        )


def load_history():
    with sqlite3.connect(DB_FILE) as conn:
        return pd.read_sql_query(
            """SELECT id, created_at, destination, start_date, days,
                      travellers, budget
               FROM trips ORDER BY id DESC""",
            conn,
        )


init_db()


# ------------------------- GEMINI AI -------------------------
def format_time_12h(value):
    """Display AI itinerary times in 12-hour format with AM/PM."""
    if value is None:
        return ""
    raw = str(value).strip()
    if not raw:
        return ""
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I %p", "%H"):
        try:
            parsed = datetime.strptime(raw.upper(), fmt)
            return parsed.strftime("%I:%M %p").lstrip("0")
        except ValueError:
            continue
    return raw


def get_api_key():
    typed_key = st.session_state.get("user_api_key", "").strip()
    if typed_key:
        return typed_key
    try:
        return st.secrets["GEMINI_API_KEY"]
    except Exception:
        return os.getenv("GEMINI_API_KEY", "")


@st.cache_data(ttl=3600, show_spinner=False)
def get_available_models(api_key):
    client = genai.Client(api_key=api_key)
    available = []
    for model in client.models.list():
        actions = getattr(model, "supported_actions", []) or []
        name = model.name.replace("models/", "")
        if "generateContent" in actions and "gemini" in name.lower():
            if not any(word in name.lower() for word in
                       ("embedding", "image", "audio", "tts", "veo", "live")):
                available.append(name)
    flash_models = [m for m in available if "flash" in m.lower()]
    return (flash_models + [m for m in available if m not in flash_models])[:8]


def ask_gemini(api_key, prompt):
    client = genai.Client(api_key=api_key)
    models = get_available_models(api_key)
    if not models:
        models = ["gemini-2.5-flash"]

    last_error = None
    for model_name in models:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={"response_mime_type": "application/json"},
            )
            raw = (response.text or "").strip()
            raw = raw.replace("```json", "").replace("```", "").strip()
            return json.loads(raw)
        except Exception as exc:
            last_error = exc
    raise RuntimeError(f"Gemini could not generate a response. Details: {last_error}")


def make_itinerary_prompt(meta, interests, style):
    return f"""
You are a practical travel planner. Create a realistic {meta['days']}-day trip plan.
Destination: {meta['destination']}
Starting location: {meta['start_location']}
Start date: {meta['start_date']}
Travellers: {meta['travellers']}
Total trip budget in INR: {meta['budget']}
Travel style: {style}
Interests: {', '.join(interests) if interests else 'general sightseeing'}

Return ONLY valid JSON in this exact structure:
{{
 "trip_summary": "short useful summary",
 "days": [
   {{
    "day": 1,
    "title": "day title",
    "stops": [
      {{
       "time": "09:00 AM",
       "place": "place name",
       "activity": "what to do",
       "category": "Sightseeing",
       "est_cost_inr": 500,
       "duration": "1.5 hours",
       "travel_note": "how to get there or practical note"
      }}
    ]
   }}
 ],
 "budget_breakdown": {{
   "transport": 0,
   "hotel": 0,
   "food": 0,
   "sightseeing": 0,
   "other": 0
 }},
 "total_estimated_cost_inr": 0,
 "accommodation_suggestions": [
   {{
    "property_name": "hotel, hostel or guesthouse name/type",
    "area": "neighbourhood or area",
    "type": "Hotel / Hostel / Guesthouse / Homestay",
    "estimated_cost_inr": 0,
    "reason": "why this stay suits the trip and budget",
    "booking_note": "remind the traveller to verify availability and current prices"
   }}
 ],
 "tips": ["tip 1", "tip 2"],
 "packing_suggestions": ["item 1", "item 2"]
}}

Rules:
- Include 3 to 5 realistic stops per day.
- Write every itinerary stop time in 12-hour format with AM/PM (for example, "1:00 PM", never "13:00").
- If the interests include Stay / Accommodation, provide EXACTLY 5 suitable accommodation suggestions. Include a useful mix of budget hotels, hostels, comfortable hotels, guesthouses or homestays where appropriate. For each, provide the property name or a clearly labelled example/type, area, type, estimated total cost for the whole group for the full trip, and a specific reason. Make the five options meaningfully different; do not repeat the same property or type.
- If Stay / Accommodation is not selected, return an empty accommodation_suggestions list.
- Include accommodation estimates in the hotel part of budget_breakdown; do not count the same stay cost twice.
- Never claim that a hotel has live availability or a confirmed price. Tell the traveller to verify details before booking.
- The budget breakdown categories must add up approximately to total_estimated_cost_inr.
- Estimate costs for the entire group, not per person.
- Keep the total at or below the budget where reasonably possible.
- Do not invent guaranteed opening hours, exact ticket prices, or real-time availability.
- If information is uncertain, say that it should be checked before travel.
- Keep activities suitable for the travel style and interests.
"""


# ------------------------- WEATHER -------------------------
@st.cache_data(ttl=1800, show_spinner=False)
def get_weather(destination):
    """Fetch a current/near-term forecast from Open-Meteo (no API key required)."""
    geo_url = "https://geocoding-api.open-meteo.com/v1/search"
    geo_response = requests.get(
        geo_url, params={"name": destination, "count": 1, "language": "en", "format": "json"},
        timeout=15,
    )
    geo_response.raise_for_status()
    results = geo_response.json().get("results", [])
    if not results:
        return None
    place = results[0]
    forecast_url = "https://api.open-meteo.com/v1/forecast"
    forecast_response = requests.get(
        forecast_url,
        params={
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 7,
        },
        timeout=15,
    )
    forecast_response.raise_for_status()
    return place, forecast_response.json()


def weather_description(code):
    descriptions = {
        0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
        45: "Fog", 48: "Depositing rime fog", 51: "Light drizzle",
        53: "Moderate drizzle", 55: "Dense drizzle", 61: "Slight rain",
        63: "Moderate rain", 65: "Heavy rain", 71: "Slight snow",
        73: "Moderate snow", 75: "Heavy snow", 80: "Rain showers",
        81: "Moderate rain showers", 82: "Violent rain showers",
        95: "Thunderstorm",
    }
    return descriptions.get(code, "Weather conditions vary")


# ------------------------- MAP -------------------------
@st.cache_data(ttl=86400, show_spinner=False)
def geocode_place(place_name, destination):
    query = f"{place_name}, {destination}"
    response = requests.get(
        "https://nominatim.openstreetmap.org/search",
        params={"q": query, "format": "json", "limit": 1},
        headers={"User-Agent": "AITravelPlannerStudentProject/1.0"},
        timeout=15,
    )
    response.raise_for_status()
    data = response.json()
    if not data:
        return None
    return float(data[0]["lat"]), float(data[0]["lon"])


def show_trip_map(plan, destination):
    locations = []
    for day in plan.get("days", []):
        for stop in day.get("stops", []):
            place = stop.get("place", "").strip()
            if place and place not in [item[0] for item in locations]:
                try:
                    coords = geocode_place(place, destination)
                    if coords:
                        locations.append((place, coords, day.get("day", "")))
                except requests.RequestException:
                    pass

    if not locations:
        st.info("Map locations could not be found automatically. Use the Google Maps links in each itinerary stop.")
        return

    avg_lat = sum(item[1][0] for item in locations) / len(locations)
    avg_lon = sum(item[1][1] for item in locations) / len(locations)
    trip_map = folium.Map(location=[avg_lat, avg_lon], zoom_start=12)
    for place, coords, day_number in locations:
        folium.Marker(
            location=coords,
            tooltip=place,
            popup=f"Day {day_number}: {place}",
            icon=folium.Icon(color="blue", icon="info-sign"),
        ).add_to(trip_map)
    st_folium(trip_map, use_container_width=True, height=450)


# ------------------------- PDF -------------------------
def create_pdf(meta, plan):
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=36, leftMargin=36)
    styles = getSampleStyleSheet()
    story = [
        Paragraph("Travel Planner - Trip Itinerary", styles["Title"]),
        Spacer(1, 10),
        Paragraph(f"<b>Destination:</b> {meta['destination']}", styles["Normal"]),
        Paragraph(f"<b>Starting location:</b> {meta['start_location']}", styles["Normal"]),
        Paragraph(f"<b>Start date:</b> {meta['start_date']}", styles["Normal"]),
        Paragraph(f"<b>Duration:</b> {meta['days']} days", styles["Normal"]),
        Paragraph(f"<b>Travellers:</b> {meta['travellers']}", styles["Normal"]),
        Paragraph(f"<b>Budget:</b> INR {meta['budget']:,}", styles["Normal"]),
        Spacer(1, 12),
    ]

    for day_item in plan.get("days", []):
        story.append(Paragraph(
            f"Day {day_item.get('day', '')}: {day_item.get('title', '')}",
            styles["Heading2"],
        ))
        table_data = [["Time", "Place", "Activity", "Estimated cost (INR)"]]
        for stop in day_item.get("stops", []):
            table_data.append([
                format_time_12h(stop.get("time", "")),
                str(stop.get("place", "")),
                str(stop.get("activity", "")),
                f"{int(stop.get('est_cost_inr', 0)):,}",
            ])
        table = Table(table_data, repeatRows=1, colWidths=[55, 105, 245, 95])
        table.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#253858")),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("PADDING", (0, 0), (-1, -1), 5),
        ]))
        story.extend([table, Spacer(1, 12)])

    story.append(Paragraph("Budget breakdown", styles["Heading2"]))
    breakdown = plan.get("budget_breakdown", {})
    for key, value in breakdown.items():
        story.append(Paragraph(f"{key.title()}: INR {int(value):,}", styles["Normal"]))
    story.append(Paragraph(
        f"<b>Estimated total: INR {int(plan.get('total_estimated_cost_inr', 0)):,}</b>",
        styles["Normal"],
    ))
    story.append(Spacer(1, 10))

    for heading, key in [("Travel tips", "tips"), ("Packing suggestions", "packing_suggestions")]:
        story.append(Paragraph(heading, styles["Heading2"]))
        for item in plan.get(key, []):
            story.append(Paragraph(f"• {item}", styles["Normal"]))

    doc.build(story)
    buffer.seek(0)
    return buffer.getvalue()


# ------------------------- SIDEBAR -------------------------
with st.sidebar:
    st.header("⚙️ Settings")
   
if "GEMINI_API_KEY" in st.secrets:
    st.session_state["user_api_key"] = st.secrets["GEMINI_API_KEY"]
else:
    st.text_input(
        "Gemini API key",
        type="password",
        key="user_api_key",
        help="Get a key from https://aistudio.google.com/app/apikey"
    )

    st.caption("Your typed key is used for this session. Do not share it.")
    st.divider()
    st.subheader("About this project")
    st.write("Your trip companion for itineraries, stays, weather, budgets, maps and travel memories.")
    st.caption("Weather and map services need an internet connection.")


# ------------------------- MAIN UI -------------------------
st.title("✈️ Travel Planner")
st.markdown("Plan smarter trips with AI-generated itineraries, budget insights, weather and maps.")

with st.container(border=True):
    st.subheader("🌍 Plan your trip")
    c1, c2 = st.columns(2)
    with c1:
        destination = st.text_input("Destination city", placeholder="e.g. Paris, Goa, Manali")
        start_location = st.text_input("Starting location", placeholder="e.g. Pune, India")
        start_date = st.date_input("Trip start date", value=date.today() + timedelta(days=7), min_value=date.today())
        days = st.slider("Number of days", 1, 14, 3)
    with c2:
        budget = st.number_input("Total budget for the group (₹)", min_value=1000, value=30000, step=1000)
        travellers = st.number_input("Number of travellers", min_value=1, max_value=20, value=2)
        style = st.selectbox("Travel style", ["Budget", "Comfortable", "Luxury"])
        interests = st.multiselect(
            "Your interests",
            ["Beaches", "Food", "History", "Nature", "Adventure", "Shopping",
             "Nightlife", "Temples", "Photography", "Museums", "Local culture",
             "Stay / Accommodation"],
            default=["Food", "Nature"],
        )

    generate = st.button("✨ Generate my travel plan", type="primary", use_container_width=True)

if generate:
    api_key = get_api_key()
    if not destination.strip():
        st.warning("Please enter a destination.")
    elif not start_location.strip():
        st.warning("Please enter your starting location.")
    elif not api_key:
        st.error("Add your Gemini API key in the left sidebar before generating a plan.")
    else:
        # Clear the previous result before generating a new trip, so an old itinerary
        # is never shown if the new request fails.
        st.session_state.pop("current_plan", None)
        st.session_state.pop("current_meta", None)
        # A new trip must start with a completely fresh assistant conversation.
        st.session_state.pop("last_chat_answer", None)
        st.session_state.pop("last_chat_trip_id", None)
        new_trip_id = uuid.uuid4().hex
        st.session_state["current_trip_id"] = new_trip_id
        meta = {
            "destination": destination.strip(),
            "start_location": start_location.strip(),
            "start_date": start_date.isoformat(),
            "days": int(days),
            "travellers": int(travellers),
            "budget": int(budget),
        }
        with st.spinner("AI is preparing your itinerary..."):
            try:
                prompt = make_itinerary_prompt(meta, interests, style)
                plan = ask_gemini(api_key, prompt)
                st.session_state["current_plan"] = plan
                st.session_state["current_meta"] = meta
                save_trip(meta, plan)
                st.success("Your trip plan is ready!")
            except Exception as exc:
                st.error("Could not generate the itinerary. Check your API key and internet connection.")
                st.caption(str(exc)[:500])

plan = st.session_state.get("current_plan")
meta = st.session_state.get("current_meta")

if plan and meta:
    st.divider()
    st.header(f"🧳 Your {meta['days']}-day trip to {meta['destination']}")
    summary = plan.get("trip_summary", "")
    if summary:
        st.write(summary)

    total = int(plan.get("total_estimated_cost_inr", 0) or 0)
    per_person = round(total / max(meta["travellers"], 1))
    m1, m2, m3 = st.columns(3)
    m1.metric("Estimated total cost", f"₹{total:,}")
    m2.metric("Your group budget", f"₹{meta['budget']:,}")
    m3.metric("Approx. per person", f"₹{per_person:,}")

    if total > meta["budget"]:
        st.warning("The estimated trip cost is above your budget. Try a lower-cost travel style or fewer activities.")
    else:
        st.success(f"Estimated remaining budget: ₹{meta['budget'] - total:,}")

    tab_itinerary, tab_stay, tab_budget, tab_weather, tab_map, tab_tips = st.tabs(
        ["🗓️ Itinerary", "🏨 Stay options", "📊 Budget analysis", "🌦️ Weather", "🗺️ Map", "💡 Travel tips"]
    )

    with tab_itinerary:
        for day_item in plan.get("days", []):
            with st.expander(f"Day {day_item.get('day', '')} — {day_item.get('title', 'Explore')}", expanded=True):
                for stop in day_item.get("stops", []):
                    place = stop.get("place", "Location")
                    map_query = requests.utils.quote(f"{place}, {meta['destination']}")
                    # Text-only itinerary: no destination-photo box or broken image placeholders.
                    with st.container(border=True):
                        st.markdown(f"### 🕒 {format_time_12h(stop.get('time', ''))} · {place}")
                        st.write(stop.get("activity", ""))
                        details = []
                        if stop.get("duration"):
                            details.append(f"⏱️ {stop['duration']}")
                        if stop.get("category"):
                            details.append(f"🏷️ {stop['category']}")
                        details.append(f"💰 Approx. ₹{int(stop.get('est_cost_inr', 0)):,}")
                        st.caption(" | ".join(details))
                        if stop.get("travel_note"):
                            st.info(stop["travel_note"])
                        st.markdown(
                            f"[Open this place in Google Maps](https://www.google.com/maps/search/?api=1&query={map_query})"
                        )
                    st.divider()

    with tab_stay:
        st.subheader("🏨 Where to stay")
        stay_options = plan.get("accommodation_suggestions", []) or []
        if stay_options:
            st.caption("AI-generated stay ideas. These are suggestions, not live bookings or confirmed availability.")
            for idx, stay in enumerate(stay_options, start=1):
                with st.container(border=True):
                    st.markdown(f"### {idx}. {stay.get('property_name', 'Suggested accommodation')}")
                    st.write(f"**Area:** {stay.get('area', 'Check central areas near your planned activities')}")
                    st.write(f"**Type:** {stay.get('type', 'Accommodation')}")
                    cost = int(stay.get("estimated_cost_inr", 0) or 0)
                    st.write(f"**Estimated stay cost for the group:** ₹{cost:,}")
                    if stay.get("reason"):
                        st.write(stay["reason"])
                    if stay.get("booking_note"):
                        st.caption(stay["booking_note"])
            st.info("Check recent reviews, location, cancellation rules and actual room prices before booking.")
        else:
            st.info("To get hotel, hostel or homestay ideas, select ‘Stay / Accommodation’ under Your interests and generate a new travel plan.")

    with tab_budget:
        breakdown = plan.get("budget_breakdown", {})
        if breakdown:
            budget_df = pd.DataFrame(
                [{"Category": key.title(), "Amount (₹)": int(value or 0)}
                 for key, value in breakdown.items()]
            )
            left, right = st.columns(2)
            with left:
                st.subheader("Expense distribution")
                fig = px.pie(budget_df, names="Category", values="Amount (₹)", hole=0.45)
                st.plotly_chart(fig, use_container_width=True)
            with right:
                st.subheader("Category-wise spending")
                fig2 = px.bar(budget_df, x="Category", y="Amount (₹)", text_auto=True)
                st.plotly_chart(fig2, use_container_width=True)
            st.caption("These are AI-generated estimates. Verify actual prices before booking.")
        else:
            st.info("The AI response did not include a budget breakdown.")

    with tab_weather:
        st.subheader(f"Weather in {meta['destination']}")
        st.caption("Current conditions and the available 7-day forecast. Forecasts may not cover your entire trip.")
        try:
            weather_result = get_weather(meta["destination"])
            if weather_result:
                place_info, weather = weather_result
                current = weather.get("current", {})
                w1, w2, w3, w4 = st.columns(4)
                w1.metric("Temperature", f"{current.get('temperature_2m', '—')} °C")
                w2.metric("Feels like", f"{current.get('apparent_temperature', '—')} °C")
                w3.metric("Humidity", f"{current.get('relative_humidity_2m', '—')}%")
                w4.metric("Wind", f"{current.get('wind_speed_10m', '—')} km/h")
                st.info(f"Current condition: {weather_description(current.get('weather_code', -1))}")
                daily = weather.get("daily", {})
                if daily.get("time"):
                    weather_df = pd.DataFrame({
                        "Date": daily["time"],
                        "Maximum (°C)": daily["temperature_2m_max"],
                        "Minimum (°C)": daily["temperature_2m_min"],
                        "Rain chance (%)": daily["precipitation_probability_max"],
                    })
                    st.dataframe(weather_df, use_container_width=True, hide_index=True)
                st.caption(f"Weather location: {place_info.get('name')}, {place_info.get('country', '')}. Source: Open-Meteo.")
            else:
                st.warning("Weather location was not found. Try entering a larger city name.")
        except requests.RequestException:
            st.warning("Weather service is temporarily unavailable. Please try again later.")

    with tab_map:
        st.subheader("Places in your itinerary")
        st.write("The map tries to locate the places mentioned by the AI. If a marker is missing, use the Google Maps link in the itinerary.")
        show_trip_map(plan, meta["destination"])

    with tab_tips:
        st.subheader("Practical travel tips")
        for tip in plan.get("tips", []):
            st.markdown(f"- {tip}")
        st.subheader("Packing suggestions")
        for item in plan.get("packing_suggestions", []):
            st.markdown(f"- {item}")

    st.divider()
    st.subheader(f"🤖 Ask your travel assistant about {meta['destination']}")
    # Tie the chat widgets and answer to this exact itinerary. This prevents an
    # answer from a previous destination from appearing under a newly generated trip.
    current_trip_id = st.session_state.get("current_trip_id")
    if not current_trip_id:
        current_trip_id = "trip-" + str(abs(hash(json.dumps(meta, sort_keys=True))))
        st.session_state["current_trip_id"] = current_trip_id
    chat_question_key = f"chat_question_{current_trip_id}"
    question = st.text_input(
        f"Ask a question about your {meta['destination']} trip",
        placeholder=f"e.g. What are the best things to do in {meta['destination']}?",
        key=chat_question_key,
    )
    if st.button("Ask AI", key=f"ask_trip_ai_{current_trip_id}"):
        api_key = get_api_key()
        if not question.strip():
            st.warning("Type a question first.")
        elif not api_key:
            st.error("Add your Gemini API key in the sidebar.")
        else:
            with st.spinner("Thinking..."):
                try:
                    answer = ask_gemini(
                        api_key,
                        "You are a helpful travel assistant. Use this trip plan as context:\n"
                        + json.dumps(plan)
                        + "\nUser question: " + question
                        + "\nReturn JSON only: {\"answer\":\"your helpful answer\"}",
                    )
                    st.session_state["last_chat_answer"] = answer.get("answer", "I could not prepare an answer.")
                    st.session_state["last_chat_trip_id"] = current_trip_id
                except Exception as exc:
                    st.error(f"Could not get an answer: {exc}")
    if (st.session_state.get("last_chat_answer")
            and st.session_state.get("last_chat_trip_id") == current_trip_id):
        st.info(st.session_state["last_chat_answer"])

    pdf_bytes = create_pdf(meta, plan)
    st.download_button(
        "⬇️ Download complete itinerary as PDF",
        data=pdf_bytes,
        file_name=f"{meta['destination'].lower().replace(' ', '_')}_travel_itinerary.pdf",
        mime="application/pdf",
        type="primary",
    )

# ------------------------- SAVED TRIPS -------------------------
st.divider()
with st.expander("📚 My saved trips", expanded=False):
    history = load_history()
    if history.empty:
        st.caption("Your generated trips will appear here on this device.")
    else:
        st.dataframe(history, use_container_width=True, hide_index=True)
        selected_id = st.selectbox("Choose a saved trip to view", history["id"].tolist())
        if st.button("Load selected trip"):
            with sqlite3.connect(DB_FILE) as conn:
                row = conn.execute(
                    "SELECT plan_json, destination, start_location, start_date, days, travellers, budget "
                    "FROM trips WHERE id = ?", (int(selected_id),)
                ).fetchone()
            if row:
                st.session_state["current_plan"] = json.loads(row[0])
                st.session_state["current_trip_id"] = f"saved-{selected_id}-{uuid.uuid4().hex}"
                st.session_state.pop("last_chat_answer", None)
                st.session_state.pop("last_chat_trip_id", None)
                st.session_state["current_meta"] = {
                    "destination": row[1],
                    "start_location": row[2],
                    "start_date": row[3],
                    "days": row[4],
                    "travellers": row[5],
                    "budget": row[6],
                }
                st.rerun()

st.caption("Built with Python, Streamlit, Gemini API, Pandas, Plotly, Open-Meteo, Folium and SQLite. AI estimates can be inaccurate; verify prices, weather and opening hours before travel.")
