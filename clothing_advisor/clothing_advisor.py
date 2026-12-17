"""Clothing Advisor plugin for InkyPi.

Shows the "feels like" weather for the school-day hours on the left and
kid-friendly clothing suggestions on the right.

Data sources (both free, no API key needed):
  - Open-Meteo forecast + geocoding: https://open-meteo.com/
  - Zippopotam.us (US zip code -> lat/lon): https://zippopotam.us/
"""

import logging
from datetime import datetime, timedelta

import requests

from plugins.base_plugin.base_plugin import BasePlugin

logger = logging.getLogger(__name__)

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
ZIP_URL = "https://api.zippopotam.us/us/{zip_code}"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT = 15

# ---------------------------------------------------------------------------
# Tweakable clothing rules (all temperatures are "feels like" in Fahrenheit)
# ---------------------------------------------------------------------------
DEFAULT_SHORTS_MIN_F = 60      # shorts at/above this, full pants below
HAT_MAX_F = 40                 # warm hat at/below this
GLOVES_MAX_F = 35              # gloves at/below this
SCARF_MAX_F = 25               # scarf / neck warmer at/below this
SNOW_PANTS_MAX_F = 25          # snow pants at/below this
RAIN_PROB_PACK = 40            # % chance of rain: pack a rain jacket
RAIN_PROB_WEAR = 60            # % chance of rain: wear it, bring umbrella
WIND_NOTE_MPH = 20             # wind speed that gets a windy note
UV_NOTE = 6                    # UV index that gets a sun note
MAX_HOURLY_POINTS = 6

WMO_TEXT = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Cloudy",
    45: "Foggy", 48: "Foggy",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Rain showers", 82: "Heavy showers",
    85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm", 99: "Thunderstorm",
}
SNOW_CODES = {71, 73, 75, 77, 85, 86}
RAIN_CODES = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99}

US_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas",
    "ca": "california", "co": "colorado", "ct": "connecticut", "de": "delaware",
    "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho",
    "il": "illinois", "in": "indiana", "ia": "iowa", "ks": "kansas",
    "ky": "kentucky", "la": "louisiana", "me": "maine", "md": "maryland",
    "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska",
    "nv": "nevada", "nh": "new hampshire", "nj": "new jersey",
    "nm": "new mexico", "ny": "new york", "nc": "north carolina",
    "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon",
    "pa": "pennsylvania", "ri": "rhode island", "sc": "south carolina",
    "sd": "south dakota", "tn": "tennessee", "tx": "texas", "ut": "utah",
    "vt": "vermont", "va": "virginia", "wa": "washington",
    "wv": "west virginia", "wi": "wisconsin", "wy": "wyoming",
    "dc": "district of columbia",
}


class ClothingAdvisor(BasePlugin):
    def generate_settings_template(self):
        template_params = super().generate_settings_template()
        template_params["style_settings"] = False
        return template_params

    def generate_image(self, settings, device_config):
        query = (settings.get("location") or "").strip()
        if not query:
            raise RuntimeError("Enter a zip code or city name in the plugin settings.")

        units = settings.get("units", "fahrenheit")
        use_c = units == "celsius"
        start_hour = _to_int(settings.get("schoolStartHour"), 7)
        end_hour = _to_int(settings.get("schoolEndHour"), 16)
        if end_hour <= start_hour:
            raise RuntimeError("School end time must be later than the start time.")

        shorts_min_f = DEFAULT_SHORTS_MIN_F
        raw_shorts = (settings.get("shortsMinTemp") or "").strip()
        if raw_shorts:
            try:
                val = float(raw_shorts)
                shorts_min_f = val * 9 / 5 + 32 if use_c else val
            except ValueError:
                raise RuntimeError("Shorts temperature must be a number.")

        place = _geocode(query)
        forecast = _fetch_forecast(place["lat"], place["lon"])
        data = _school_window(forecast, start_hour, end_hour)
        advice = build_advice(data, shorts_min_f)

        template_params = _build_template_params(
            place, data, advice, use_c, start_hour, end_hour, settings
        )

        dimensions = device_config.get_resolution()
        if device_config.get_config("orientation") == "vertical":
            dimensions = dimensions[::-1]

        return self.render_image(
            dimensions,
            "clothing_advisor.html",
            "clothing_advisor.css",
            template_params,
        )


# ---------------------------------------------------------------------------
# Location + weather
# ---------------------------------------------------------------------------
def _to_int(value, default):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _get_json(url, params=None):
    try:
        resp = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        logger.error("Request to %s failed: %s", url, exc)
        raise RuntimeError("Could not reach the weather service. Check the internet connection.")
    if resp.status_code == 404:
        return None
    if not resp.ok:
        logger.error("%s returned %s: %s", url, resp.status_code, resp.text[:200])
        raise RuntimeError(f"Weather service error ({resp.status_code}). Try again later.")
    return resp.json()


def _geocode(query):
    """Turn a US zip code or a city name ("Madison, WI") into lat/lon."""
    q = query.strip()

    zip_part = q.split("-")[0]
    if zip_part.isdigit() and len(zip_part) == 5:
        data = _get_json(ZIP_URL.format(zip_code=zip_part))
        if data and data.get("places"):
            p = data["places"][0]
            return {
                "lat": float(p["latitude"]),
                "lon": float(p["longitude"]),
                "name": f"{p['place name']}, {p['state abbreviation']}",
            }
        # fall through: try Open-Meteo, it also understands some postal codes

    parts = [s.strip() for s in q.split(",") if s.strip()]
    name = parts[0]
    qualifier = parts[1].lower() if len(parts) > 1 else None

    data = _get_json(GEOCODE_URL, {"name": name, "count": 10, "language": "en", "format": "json"})
    results = (data or {}).get("results") or []
    if qualifier:
        full_state = US_STATES.get(qualifier, qualifier)
        filtered = [
            r for r in results
            if (r.get("admin1") or "").lower() == full_state
            or (r.get("country_code") or "").lower() == qualifier
            or (r.get("country") or "").lower() == qualifier
        ]
        results = filtered or results
    if not results:
        raise RuntimeError(f"Could not find a location for '{query}'. Try a zip code or 'City, State'.")

    r = results[0]
    label = r["name"]
    if r.get("admin1"):
        label += f", {r['admin1']}" if r.get("country_code") != "US" else f", {_abbrev(r['admin1'])}"
    elif r.get("country"):
        label += f", {r['country']}"
    return {"lat": r["latitude"], "lon": r["longitude"], "name": label}


def _abbrev(state_name):
    for abbr, full in US_STATES.items():
        if full == state_name.lower():
            return abbr.upper()
    return state_name


def _fetch_forecast(lat, lon):
    params = {
        "latitude": lat,
        "longitude": lon,
        "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
        "hourly": "temperature_2m,apparent_temperature,precipitation_probability,precipitation,weather_code,wind_speed_10m",
        "daily": "uv_index_max",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "auto",
        "forecast_days": 2,
    }
    data = _get_json(FORECAST_URL, params)
    if not data or "hourly" not in data or "current" not in data:
        raise RuntimeError("Weather service returned no forecast data.")
    return data


def _school_window(forecast, start_hour, end_hour):
    """Pick the hours of the school day (today, or tomorrow once school is over)."""
    now = datetime.fromisoformat(forecast["current"]["time"])
    target = now.date()
    day_label = "Today"
    if now.hour >= end_hour:
        target = target + timedelta(days=1)
        day_label = "Tomorrow"

    hourly = forecast["hourly"]
    rows = []
    for i, t in enumerate(hourly["time"]):
        dt = datetime.fromisoformat(t)
        if dt.date() == target and start_hour <= dt.hour <= end_hour:
            rows.append({
                "dt": dt,
                "feels": hourly["apparent_temperature"][i],
                "actual": hourly["temperature_2m"][i],
                "precip_prob": hourly["precipitation_probability"][i] or 0,
                "precip": hourly["precipitation"][i] or 0,
                "code": hourly["weather_code"][i] or 0,
                "wind": hourly["wind_speed_10m"][i] or 0,
            })
    rows = [r for r in rows if r["feels"] is not None]
    if not rows:
        raise RuntimeError("No forecast hours available for the school-day window.")

    for r in rows:
        if r["actual"] is None:
            r["actual"] = r["feels"]
    feels = [r["feels"] for r in rows]
    uv = 0
    try:
        daily_times = forecast["daily"]["time"]
        idx = daily_times.index(target.isoformat())
        uv = forecast["daily"]["uv_index_max"][idx] or 0
    except (ValueError, KeyError, IndexError):
        pass

    current = forecast["current"]
    in_window = day_label == "Today" and start_hour <= now.hour <= end_hour
    return {
        "rows": rows,
        "day_label": day_label,
        "date": target,
        "low": min(feels),
        "high": max(feels),
        "avg": sum(feels) / len(feels),
        "precip_prob_max": max(r["precip_prob"] for r in rows),
        "precip_total": sum(r["precip"] for r in rows),
        "wind_max": max(r["wind"] for r in rows),
        "code": max(r["code"] for r in rows),
        "uv": uv,
        "snow": any(r["code"] in SNOW_CODES for r in rows),
        "rain": any(r["code"] in RAIN_CODES for r in rows),
        "avg_actual": sum(r["actual"] for r in rows) / len(rows),
        "current_actual": current.get("temperature_2m") if in_window else None,
        "current_feels": current.get("apparent_temperature") if in_window else None,
        "current_code": current.get("weather_code") if in_window else None,
    }


# ---------------------------------------------------------------------------
# Clothing rules
# ---------------------------------------------------------------------------
def _band(temp_f):
    if temp_f < 50:
        return "cold"
    if temp_f < 75:
        return "mild"
    if temp_f < 85:
        return "warm"
    return "hot"


def build_advice(data, shorts_min_f=DEFAULT_SHORTS_MIN_F):
    """Return {"headline", "band", "rows": [{"title", "text"}]} for the school day."""
    low, high, avg = data["low"], data["high"], data["avg"]
    ref = (low + avg) / 2  # lean toward the cooler part of the day
    rows = []

    # Headline
    if ref < 20:
        headline = "Bundle up! Very cold."
    elif ref < 40:
        headline = "Cold day. Winter gear!"
    elif ref < 50:
        headline = "Chilly. Wear a jacket."
    elif ref < 60:
        headline = "Cool. Bring a hoodie."
    elif ref < 75:
        headline = "Nice and mild."
    elif ref < 85:
        headline = "Warm. Stay cool."
    else:
        headline = "Hot! Stay cool and drink water."

    # Top layers
    if ref >= 80:
        top = "T-shirt. Light colors keep you cooler."
    elif ref >= 70:
        top = "T-shirt."
    elif ref >= 60:
        top = "T-shirt or a light long sleeve shirt."
    elif ref >= 50:
        top = "Long sleeve shirt with a hoodie or sweatshirt."
    elif ref >= 40:
        top = "Long sleeve shirt, hoodie, and a light jacket."
    elif ref >= 30:
        top = "Warm winter coat over a long sleeve shirt."
    elif ref >= 20:
        top = "Winter coat over a hoodie or sweater."
    else:
        top = "Your warmest coat with warm layers underneath."
    rows.append({"title": "Top", "text": top})

    # Pants
    if ref <= SNOW_PANTS_MAX_F or (data["snow"] and ref < 35):
        bottom = "Full pants. Add snow pants or warm leggings underneath."
    elif ref >= shorts_min_f:
        if low < shorts_min_f - 5:
            bottom = "Half pants (shorts). Cool morning, so full pants if you get cold easily."
        else:
            bottom = "Half pants (shorts) are good today."
    elif ref >= shorts_min_f - 5:
        bottom = "Full pants. Almost shorts weather!"
    else:
        bottom = "Full pants."
    rows.append({"title": "Pants", "text": bottom})

    # Cold-weather extras
    extras = []
    if ref <= HAT_MAX_F:
        extras.append("warm hat")
    if ref <= GLOVES_MAX_F:
        extras.append("gloves")
    if ref <= SCARF_MAX_F:
        extras.append("scarf or neck warmer")
    if extras:
        rows.append({"title": "Extras", "text": "Don't forget your " + _join(extras) + "."})

    # Rain / snow
    if data["snow"]:
        rows.append({"title": "Snow", "text": "Waterproof coat and boots. Snow is in the forecast."})
    elif data["precip_prob_max"] >= RAIN_PROB_WEAR or (data["rain"] and data["precip_total"] >= 0.1):
        rows.append({"title": "Rain", "text": "Wear a rain jacket and bring an umbrella."})
    elif data["precip_prob_max"] >= RAIN_PROB_PACK:
        rows.append({"title": "Rain", "text": "Rain is possible. Pack a rain jacket."})

    # Wind
    if data["wind_max"] >= WIND_NOTE_MPH:
        rows.append({"title": "Wind", "text": "Windy! Zip up and hold on to your hat."})

    # Shoes
    if data["snow"] or ref < 25:
        shoes = "Warm boots and thick socks."
    elif data["precip_prob_max"] >= RAIN_PROB_WEAR:
        shoes = "Waterproof shoes or boots if you have them."
    elif ref >= 75:
        shoes = "Sneakers (or sandals if school allows)."
    else:
        shoes = "Sneakers and regular socks."
    rows.append({"title": "Feet", "text": shoes})

    # Sun
    if data["uv"] >= UV_NOTE and ref >= 55:
        rows.append({"title": "Sun", "text": "Strong sun. Wear sunscreen and a cap."})

    # Big swing during the day
    swing = high - low
    if swing >= 12 and ref < 85:
        rows.append({
            "title": "Layers",
            "text": "It warms up in the afternoon. Wear layers you can take off.",
        })

    return {"headline": headline, "band": _band(ref), "rows": rows}


def _join(items):
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


# ---------------------------------------------------------------------------
# Template data
# ---------------------------------------------------------------------------
def _fmt_hour(dt):
    h = dt.hour % 12 or 12
    return f"{h}{'a' if dt.hour < 12 else 'p'}"


def _pick_hours(rows, max_points):
    if len(rows) <= max_points:
        return rows
    step = (len(rows) - 1) / (max_points - 1)
    picked, seen = [], set()
    for i in range(max_points):
        idx = round(i * step)
        if idx not in seen:
            seen.add(idx)
            picked.append(rows[idx])
    return picked


def _build_template_params(place, data, advice, use_c, start_hour, end_hour, settings):
    def conv(f):
        return round((f - 32) * 5 / 9) if use_c else round(f)

    hourly = [
        {"label": _fmt_hour(r["dt"]), "temp": conv(r["feels"]), "actual": conv(r["actual"]), "band": _band(r["feels"])}
        for r in _pick_hours(data["rows"], MAX_HOURLY_POINTS)
    ]

    if data["current_feels"] is not None:
        big_value, big_label = data["current_feels"], "Feels like now"
        code = data["current_code"]
    else:
        big_value, big_label = data["avg"], "Feels like (school day)"
        code = data["code"]

    actual_now = data["current_actual"] if data["current_actual"] is not None else data["avg_actual"]

    window = f"{_fmt_hour(datetime(2000, 1, 1, start_hour))}\u2013{_fmt_hour(datetime(2000, 1, 1, end_hour))}"

    return {
        "location": place["name"],
        "day_label": data["day_label"],
        "date_str": data["date"].strftime("%a, %b %-d"),
        "window": window,
        "big_temp": conv(big_value),
        "big_band": _band(big_value),
        "big_label": big_label,
        "actual_temp": conv(actual_now),
        "condition": WMO_TEXT.get(code, "Weather"),
        "low": conv(data["low"]),
        "high": conv(data["high"]),
        "unit": "C" if use_c else "F",
        "hourly": hourly,
        "headline": advice["headline"],
        "band": advice["band"],
        "advice": advice["rows"],
        "plugin_settings": settings,
    }
