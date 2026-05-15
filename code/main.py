"""
Insurance Lead Scoring Engine
-----------------------------
Source A: Chicago Data Portal (Tavern Licenses)
Source B: OpenStreetMap (Overpass API - Bars in Chicago)
"""

import requests
import pandas as pd
from datetime import datetime
import re
from rapidfuzz import process, fuzz

def clean_text(text):
    """Normalize text by stripping punctuation and converting to lowercase."""
    if not isinstance(text, str):
        return ""
    # Remove all non-word characters (punctuation)
    text = re.sub(r'[^\w\s]', '', text)
    return text.lower().strip()

def fetch_registry_data():
    """Source A: Fetch official government license data (Chicago)."""
    print("Fetching Source A: Chicago Business Licenses...")
    # Socrata API for City of Chicago
    url = "https://data.cityofchicago.org/resource/r5kz-chrr.json"
    params = {
        "license_description": "Tavern",
        "city": "CHICAGO",
        "$limit": 500, # Pulling 500 to ensure we get a good overlap
        "$where": "expiration_date > '2024-01-01'" # Focus on active/recently active
    }
    response = requests.get(url, params=params)
    response.raise_for_status()
    data = response.json()
    
    df = pd.DataFrame(data)
    # Filter to needed columns
    df = df[['legal_name', 'doing_business_as_name', 'address', 'expiration_date']]
    df['expiration_date'] = pd.to_datetime(df['expiration_date'])
    return df

def fetch_realworld_data():
    """Source B: Fetch real-world business footprints (OpenStreetMap)."""
    print("Fetching Source B: OpenStreetMap (Overpass API)...")
    overpass_url = "https://overpass-api.de/api/interpreter"
    
    # Query for bars/pubs in Chicago
    overpass_query = """
    [out:json];
    area["name"="Chicago"]->.searchArea;
    (
      node["amenity"="bar"](area.searchArea);
      node["amenity"="pub"](area.searchArea);
    );
    out center;
    """
    
    # Required to prevent 406 Not Acceptable errors from OSM
    headers = {
        "User-Agent": "InsuranceLeadScoringPrototype/1.0 (Developer Assignment)",
        "Accept": "application/json"
    }
    
    response = requests.get(overpass_url, params={'data': overpass_query}, headers=headers)
    response.raise_for_status()
    elements = response.json().get('elements', [])
    
    osm_data = []
    for el in elements:
        tags = el.get('tags', {})
        if 'name' in tags:
            osm_data.append({
                'osm_name': tags.get('name'),
                'outdoor_seating': tags.get('outdoor_seating', 'no'),
                'live_music': tags.get('live_music', 'no'),
                'cuisine': tags.get('cuisine', 'unknown'),
                'address': f"{tags.get('addr:housenumber', '')} {tags.get('addr:street', '')}".strip()
            })
            
    return pd.DataFrame(osm_data)

def match_entities(registry_df, realworld_df):
    """Fuzzy matching logic to reconcile Source A and Source B."""
    print("Fuzzy matching entities (Name & Address Validation)...")
    matched_records = []
    
    # Create a list of cleaned OSM names for comparison
    realworld_df['cleaned_osm'] = realworld_df['osm_name'].apply(clean_text)
    cleaned_osm_names = realworld_df['cleaned_osm'].dropna().tolist()
    
    for _, reg_row in registry_df.iterrows():
        # Prefer DBA name for real-world matching, fallback to Legal Name
        target_name = reg_row['doing_business_as_name'] if pd.notna(reg_row['doing_business_as_name']) else reg_row['legal_name']
        cleaned_target = clean_text(target_name)
        
        # 1. NAME MATCHING
        match = process.extractOne(cleaned_target, cleaned_osm_names, scorer=fuzz.token_set_ratio)
        
        if match and match[1] >= 80: # 80% Name Similarity
            matched_string, name_score, idx = match
            rw_row = realworld_df.iloc[idx]
            
            # 2. ADDRESS VALIDATION
            # Ensuring we don't match two completely different bars with the same name
            reg_addr = clean_text(str(reg_row['address']))
            rw_addr = clean_text(str(rw_row['address']))
            address_score = fuzz.token_set_ratio(reg_addr, rw_addr)
            
            # Require Address similarity > 50% to prevent False Positives
            if address_score >= 50:
                matched_records.append({
                    "legal_name": reg_row['legal_name'],
                    "dba_name": target_name,
                    "registry_address": reg_row['address'],
                    "expiration_date": reg_row['expiration_date'],
                    "realworld_name": rw_row['osm_name'],
                    "realworld_address": rw_row['address'],
                    "outdoor_seating": rw_row['outdoor_seating'],
                    "live_music": rw_row['live_music'],
                    "name_match_score": name_score,
                    "address_match_score": address_score
                })
            
    return pd.DataFrame(matched_records)

def calculate_lead_score(df):
    """Score leads from 0-100 based on likelihood to churn broker."""
    print("Calculating lead priority scores...")
    today = pd.to_datetime('today')
    
    scores = []
    reasons = []
    
    for _, row in df.iterrows():
        score = 20 # Base Score
        reasoning = []
        
        # 1. Renewal Proximity (0-40 points)
        days_to_renewal = (row['expiration_date'] - today).days
        if 0 < days_to_renewal <= 90:
            score += 40
            reasoning.append(f"High renewal proximity: {days_to_renewal} days to expiration (+40).")
        elif 90 < days_to_renewal <= 180:
            score += 20
            reasoning.append(f"Moderate renewal proximity: {days_to_renewal} days to expiration (+20).")
        else:
            reasoning.append(f"Low renewal proximity: {days_to_renewal} days to expiration (+0).")

        # 2. Risk Evolution (0-20 points)
        if str(row['outdoor_seating']).lower() in ['yes', 'true']:
            score += 10
            reasoning.append("High-hazard exposure detected: Outdoor Seating (+10).")
        if str(row['live_music']).lower() in ['yes', 'true']:
            score += 10
            reasoning.append("High-hazard exposure detected: Live Music (+10).")
            
        # 3. Operational Shifts (0-20 points)
        # Discrepancy between legal name and real-world name implies branding/management changes
        name_discrepancy = fuzz.ratio(clean_text(str(row['legal_name'])), clean_text(str(row['realworld_name'])))
        if name_discrepancy < 50:
            score += 20
            reasoning.append("High Discrepancy: Legal name differs vastly from real-world trade name (+20).")
            
        # Cap score at 100
        score = min(score, 100)
        scores.append(score)
        reasons.append(" | ".join(reasoning))
        
    df['lead_score'] = scores
    df['scoring_reasoning'] = reasons
    
    # Sort by highest score first
    return df.sort_values(by='lead_score', ascending=False)

def main():
    registry_df = fetch_registry_data()
    realworld_df = fetch_realworld_data()
    
    matched_df = match_entities(registry_df, realworld_df)
    
    # Drop duplicates in case multiple licenses map to the same real-world bar
    matched_df = matched_df.drop_duplicates(subset=['legal_name'])
    
    scored_df = calculate_lead_score(matched_df)
    
    # Export Top 20 Leads
    top_20 = scored_df.head(20)
    top_20.to_csv("top_20_priority_leads.csv", index=False)
    
    print("\nSuccess! Generated 'top_20_priority_leads.csv'.")
    
    pd.set_option('display.max_columns', None)
    pd.set_option('display.max_colwidth', 100)
    print(top_20[['dba_name', 'lead_score', 'scoring_reasoning']].head())

if __name__ == "__main__":
    main()