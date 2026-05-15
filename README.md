Reflection: Insurance Lead Scoring Engine

This project focused on building a prototype system that identifies high-priority commercial insurance leads by combining government registry data with real-world business signals. As a developer, my initial focus was primarily on the technical implementation of data ingestion, matching, and scoring logic. Through feedback and iteration, I improved not just the code, but also my understanding of how these signals translate into business value for insurance workflows.

1. Data Integrity & Entity Matching

A key challenge was handling messy, real-world data where business names and addresses do not align cleanly across sources. I used fuzzy matching (RapidFuzz) combined with spatial filtering (Haversine distance) to improve entity resolution between the Chicago registry and OpenStreetMap.

However, I learned that not all mismatches are meaningful signals. For example, comparing legal entity names to OSM trade names created false “operational shift” signals. I refined the approach to focus on trade-name and spatial proximity alignment, which is more consistent with real-world business identity matching.

This improved the reliability of matches and reduced noise in downstream scoring.

2. Business Logic & Lead Scoring Improvements

Initially, the scoring system over-emphasized entity matching confidence and OpenStreetMap signals. Through feedback, I realized that OSM is better suited for spatial validation rather than behavioral risk detection.

I adjusted the scoring model to better reflect insurance-relevant factors:

Renewal proximity (primary urgency driver)
Yelp-based business category signals (risk exposure proxy)
Customer activity levels (review volume as a proxy for business scale)

This shift improved the logic from being technically driven to more aligned with insurance underwriting priorities, where business exposure and renewal timing are more important than data matching confidence.

3. Data Source Selection Insight

One important learning was the importance of choosing data sources based on signal completeness, not just accessibility. OpenStreetMap was useful for geospatial verification, but insufficient for behavioral attributes like live music or outdoor seating.

Yelp provided stronger structured signals for business categories and activity levels, which made it a more reliable source for risk-related features. This highlighted the importance of evaluating whether a dataset actually contains the fields needed for modeling, rather than assuming availability from free sources.

4. AI Usage in Development Workflow

I used AI tools (Cursor/LLM assistance) to accelerate several parts of the workflow, particularly:

Designing fuzzy matching strategies for entity resolution
Debugging API integration issues (OSM and Yelp responses)
Refining feature engineering logic for scoring
Improving code structure and readability

Rather than relying on AI for full solutions, I used it iteratively to validate approaches, identify weak assumptions, and refine implementation decisions. This helped speed up development while still maintaining control over business logic and final outputs.

5. Scaling Approach (USA-wide system)

If this system were scaled beyond a prototype, I would focus on:

Replacing OSM-heavy matching with stronger commercial datasets (e.g., Google Places or licensed business data)
Introducing distributed processing for registry ingestion across states
Standardizing entity resolution pipelines per region
Adding model calibration using historical churn or renewal outcomes if available

The main challenge at scale would not be computation, but maintaining consistent data quality and entity matching accuracy across heterogeneous datasets.

Conclusion

Overall, this project helped me move from a purely technical implementation mindset toward a more business-aware perspective. While my initial approach focused heavily on building a working pipeline, the feedback helped me understand that the real value lies in selecting the right signals, validating assumptions in the data, and ensuring the output aligns with how insurance brokers actually prioritize leads.

The final system is still a prototype, but it now better reflects real-world lead prioritization logic and demonstrates a clearer balance between engineering execution and business reasoning.
