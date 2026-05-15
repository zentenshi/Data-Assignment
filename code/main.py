"""
Insurance Lead Scoring Engine
-----------------------------
This tool identifies high-priority sales leads for commercial insurance brokers.
It merges official government registry data (Chicago Data Portal) with real-world
footprints (OpenStreetMap & Yelp) using Spatial Blocking and Fuzzy Matching.
"""

import os
import re
import math
import time
import logging
import requests
import pandas as pd
from typing import Optional, Tuple, List, Dict, Any

from dotenv import load_dotenv
from rapidfuzz import process, fuzz

# Configure standard logging
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

load_dotenv()

YELP_API_KEY = os.getenv("YELP_API_KEY")
if not YELP_API_KEY:
    raise ValueError("Missing YELP_API_KEY. Please add it to your .env file.")

CHICAGO_API = "https://data.cityofchicago.org/resource/r5kz-chrr.json"
YELP_API = "https://api.yelp.com/v3/businesses/search"
OSM_API = "https://overpass-api.de/api/interpreter"


# =====================================================
# HELPERS
# =====================================================

def clean(text: Any) -> str:
    """Standardize strings for matching by removing punctuation and lowercasing."""
    if not isinstance(text, str):
        return ""
    return re.sub(r"[^\w\s]", "", text.lower()).strip()

def safe_float(x: Any) -> Optional[float]:
    """Safely convert variable types to float, returning None if invalid."""
    try:
        return float(x)
    except (ValueError, TypeError):
        return None

def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Calculate the great circle distance in kilometers between two points."""
    try:
        lat1, lon1, lat2, lon2 = map(float, [lat1, lon1, lat2, lon2])
    except (ValueError, TypeError):
        return 999.0

    R = 6371  # Radius of Earth in kilometers
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2 +
        math.cos(math.radians(lat1)) *
        math.cos(math.radians(lat2)) *
        math.sin(dlon / 2) ** 2
    )
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# =====================================================
# DATA INGESTION
# =====================================================

def fetch_registry_data(limit: int = 150) -> pd.DataFrame:
    """Fetch official business registry data (Source A)."""
    logging.info(f"Fetching official registry data from Chicago Data Portal...")
    params = {
        "license_description": "Tavern",
        "$limit": limit
    }
    r = requests.get(CHICAGO_API, params=params)
    r.raise_for_status()
    
    df = pd.DataFrame(r.json())
    
    # Clean and standardize registry data
    df["expiration_date"] = pd.to_datetime(df["expiration_date"], errors="coerce")
    today = pd.to_datetime("today")
    
    # 1. Drop businesses with expired licenses
    # 2. Drop businesses missing DBA name
    # 3. Drop businesses missing coordinates (Critical for Spatial Blocking)
    df = df[df["expiration_date"].notna() & (df["expiration_date"] >= today)]
    df = df.dropna(subset=["doing_business_as_name", "latitude", "longitude"])
    
    # Limit to 100 for prototype constraints
    df = df.head(100).copy()
    logging.info(f"Retained {len(df)} valid registry leads for processing.")
    return df

def fetch_osm() -> pd.DataFrame:
    """Fetch all bars/pubs in Chicago via OpenStreetMap (Source B1)."""
    logging.info("Fetching OpenStreetMap spatial footprints...")
    query = """
    [out:json][timeout:25];
    area["name"="Chicago"]->.a;
    (
      node["amenity"="bar"](area.a);
      node["amenity"="pub"](area.a);
      node["amenity"="nightclub"](area.a);
    );
    out;
    """
    r = requests.get(OSM_API, params={"data": query}, headers={"User-Agent": "lead-engine/1.0"})
    r.raise_for_status()
    
    rows = []
    for e in r.json().get("elements", []):
        tags = e.get("tags", {})
        if "name" not in tags:
            continue
        rows.append({
            "name": tags.get("name"),
            "lat": safe_float(e.get("lat")),
            "lon": safe_float(e.get("lon"))
        })
    logging.info(f"Fetched {len(rows)} businesses from OSM.")
    return pd.DataFrame(rows)

def fetch_yelp_for_leads(registry_df: pd.DataFrame) -> Dict[str, dict]:
    """Fetch Yelp data directly for targeted leads to conserve API limits (Source B2)."""
    logging.info("Enriching target leads with Yelp real-world data...")
    headers = {"Authorization": f"Bearer {YELP_API_KEY}"}
    yelp_data = {}
    
    for index, row in registry_df.iterrows():
        lat, lon = safe_float(row["latitude"]), safe_float(row["longitude"])
        dba_name = row["doing_business_as_name"]
        
        params = {
            "latitude": lat,
            "longitude": lon,
            "radius": 150, # Tight 150m radius search
            "term": dba_name,
            "limit": 1
        }
        
        try:
            r = requests.get(YELP_API, headers=headers, params=params)
            data = r.json()
            if data.get("businesses"):
                biz = data["businesses"][0]
                yelp_data[index] = {
                    "yelp_name": biz.get("name"),
                    "yelp_rating": biz.get("rating", 0),
                    "yelp_reviews": biz.get("review_count", 0),
                    "yelp_categories": [c["title"].lower() for c in biz.get("categories", [])]
                }
            else:
                yelp_data[index] = None
        except Exception as e:
            logging.warning(f"Yelp API error for {dba_name}: {e}")
            yelp_data[index] = None
            
        time.sleep(0.3) # Respect Yelp's 500/day limit and prevent 429s
        
    return yelp_data


# =====================================================
# ENTITY RESOLUTION & SCORING LOGIC
# =====================================================

def match_osm_identity(reg_row: pd.Series, osm_df: pd.DataFrame) -> Tuple[Optional[pd.Series], float, List[str]]:
    """Match Registry to OSM using Spatial Blocking -> Text Matching."""
    target_name = clean(reg_row["doing_business_as_name"])
    target_lat = safe_float(reg_row["latitude"])
    target_lon = safe_float(reg_row["longitude"])

    # 1. SPATIAL BLOCKING: Filter OSM nodes to within 1.5km (Reduces complexity drastically)
    nearby_osm = osm_df[osm_df.apply(
        lambda row: haversine(target_lat, target_lon, row["lat"], row["lon"]) <= 1.5, 
        axis=1
    )].copy()

    if nearby_osm.empty:
        return None, 0.0, ["No spatial matches within 1.5km"]

    # 2. TEXT MATCHING: Run RapidFuzz only on nearby candidates
    nearby_osm['match_score'] = nearby_osm['name'].apply(
        lambda x: fuzz.token_set_ratio(target_name, clean(x))
    )
    
    best_match = nearby_osm.loc[nearby_osm['match_score'].idxmax()]
    
    if best_match['match_score'] < 60:
        return None, 0.0, ["Nearby candidates found, but names mismatch"]

    # Calculate final confidence
    geo_dist = haversine(target_lat, target_lon, best_match["lat"], best_match["lon"])
    geo_score = max(0, 100 - (geo_dist * 50)) # Harsher penalty for distance
    confidence = (best_match['match_score'] * 0.7) + (geo_score * 0.3)
    
    reasons = []
    if geo_dist <= 0.3: reasons.append("Verified location (<300m)")
    if best_match['match_score'] > 85: reasons.append("Strong text match")

    return best_match, confidence / 100, reasons

def calculate_lead_score(reg_row: pd.Series, osm_match: Optional[pd.Series], yelp_data: Optional[dict]) -> Tuple[int, List[str]]:
    """Prioritize leads based on renewal, verification, and operational shifts."""
    score = 0
    reasons = []

    # 1. Renewal Proximity
    days_to_renewal = (reg_row["expiration_date"] - pd.to_datetime("today")).days
    if days_to_renewal <= 60:
        score += 40
        reasons.append(f"Critical Renewal ({days_to_renewal} days)")
    elif days_to_renewal <= 120:
        score += 20
        reasons.append(f"Upcoming Renewal ({days_to_renewal} days)")

    # 2. Operational Footprint Verification

    if osm_match is not None:
        score += min(10, int(osm_match.get("confidence", 0) * 10)) if hasattr(osm_match, "get") else 8
        reasons.append("Spatial identity verified (OSM)")
    else:
        score -= 5
        reasons.append("No spatial verification (OSM missing)")

    # 3. Real-World Risk & Operational Shifts (Yelp Data)
    if yelp_data:
        categories = str(yelp_data.get("yelp_categories", []))
        
        # Look for discrepancies (Registry says Tavern, Real world says Nightclub)
        if any(risk_word in categories for risk_word in ["nightclub", "dance club", "music venue"]):
            score += 30
            reasons.append("HIGH RISK SHIFT: Operating as Nightclub/Venue")
            
        if any(risk_word in categories for risk_word in ["dive bar", "sports bar"]):
            score += 10
            reasons.append("Standard High-Traffic Category")
        
        reviews = yelp_data.get("yelp_reviews", 0)

        if reviews > 500:
            score += 15
            reasons.append("Very high customer traffic (500+ reviews)")
        elif reviews > 200:
            score += 10
            reasons.append("High customer traffic (200+ reviews)")
        elif reviews > 50:
            score += 5
            reasons.append("Moderate customer activity")
    
    if yelp_data:
        if osm_match is None:
            score += 5
            reasons.append("Operational shift detected (Yelp without registry match)")

    return min(100, score), reasons


# =====================================================
# PIPELINE EXECUTION
# =====================================================

def build_leads_engine() -> pd.DataFrame:
    """Orchestrate the ingestion, matching, and scoring pipeline."""
    reg_df = fetch_registry_data()
    osm_df = fetch_osm()
    yelp_dict = fetch_yelp_for_leads(reg_df)

    results = []
    logging.info("Executing entity resolution and scoring engine...")

    for index, row in reg_df.iterrows():
        # Match against OSM footprint
        osm_match, osm_conf, osm_reason = match_osm_identity(row, osm_df)
        
        # Retrieve mapped Yelp data
        y_data = yelp_dict.get(index)
        
        # Score the lead
        lead_score, score_reasons = calculate_lead_score(row, osm_match, y_data)

        # Append to results
        results.append({
            "registry_dba": row["doing_business_as_name"],
            "address": row.get("address", "Unknown"),
            "expiration_date": row["expiration_date"].strftime("%Y-%m-%d"),
            "lead_score": lead_score,
            
            "osm_matched_name": osm_match["name"] if osm_match is not None else "No Match",
            "osm_confidence": round(osm_conf, 2),
            
            "yelp_matched_name": y_data["yelp_name"] if y_data else "No Match",
            "yelp_categories": ", ".join(y_data["yelp_categories"]) if y_data else "N/A",
            "yelp_reviews": y_data["yelp_reviews"] if y_data else 0,
            
            "scoring_logic": " | ".join(osm_reason + score_reasons)
        })

    # Sort by highest score, take Top 20 Priority Leads
    final_df = pd.DataFrame(results).sort_values("lead_score", ascending=False).head(20)
    return final_df

def main():
    try:
        final_leads = build_leads_engine()
        output_file = "top_20_priority_leads.csv"
        final_leads.to_csv(output_file, index=False)
        logging.info(f"Success! Top 20 leads saved to {output_file}")
        
        # Display the top 3 in terminal for quick verification
        print("\n--- TOP 3 PRIORITY LEADS ---")
        print(final_leads[['registry_dba', 'lead_score', 'scoring_logic']].head(3).to_markdown(index=False))
        
    except Exception as e:
        logging.error(f"Pipeline failed: {e}")

if __name__ == "__main__":
    main()