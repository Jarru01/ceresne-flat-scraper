"""
Optional bonus: simple Streamlit app to view and filter the scraped listings.

Run from the project root:
    streamlit run bonus/app.py
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

BASE_DIR = Path(__file__).resolve().parents[1]
CSV_PATH = BASE_DIR / "listings.csv"


@st.cache_data
def load_data() -> pd.DataFrame:
    if not CSV_PATH.exists():
        st.error(f"Missing {CSV_PATH}. Run the scraper first: python scraper.py")
        st.stop()
    df = pd.read_csv(CSV_PATH, dtype={"flat_id": str})
    return df


def main() -> None:
    st.set_page_config(page_title="Čerešne listings", page_icon="🏠", layout="wide")
    st.title("Čerešne – scraped listings")
    df = load_data()

    st.sidebar.header("Filters")
    statuses = sorted(df["status"].dropna().unique())
    phases = sorted(df["phase"].dropna().unique())
    sel_status = st.sidebar.multiselect("Availability status", statuses, default=statuses)
    sel_phase = st.sidebar.multiselect("Project phase", phases, default=phases)

    min_price, max_price = st.sidebar.slider(
        "Price range (€)", 0, 900_000, (0, 900_000), step=10_000
    )

    filtered = df[
        df["status"].isin(sel_status)
        & df["phase"].isin(sel_phase)
        & df["price_discounted_eur"].fillna(0).between(min_price, max_price)
    ]

    st.metric("Total listings", len(df))
    st.metric("After filters", len(filtered))

    st.subheader("Listings by status")
    st.bar_chart(df["status"].value_counts())

    st.subheader("Listings table")
    st.dataframe(filtered, use_container_width=True, hide_index=True)

    st.subheader("Summary")
    if len(filtered):
        price_col = "price_discounted_eur"
        with_price = filtered[filtered[price_col].notna()]
        st.write(f"Median discounted price: {with_price[price_col].median():,.0f} €")
        st.write(f"Cheapest available: {with_price[price_col].min():,.0f} €")
        st.write(f"Most expensive available: {with_price[price_col].max():,.0f} €")
        st.write(f"Median price per m²: {with_price['price_per_m2_eur'].median():,.0f} €")


if __name__ == "__main__":
    main()
