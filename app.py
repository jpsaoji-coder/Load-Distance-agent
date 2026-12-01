import io
import math
import re
import time

import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st
from geopy.geocoders import Nominatim

import engine

st.set_page_config(page_title="Load-Distance Storage Agent", page_icon="📦", layout="wide")

COORD = re.compile(r"^\s*(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*$")
ORDER_COLS = ["address", "lat", "lng", "qty"]
DEFAULT_FAC = pd.DataFrame(
    [
        ["Bhiwandi Hub", "Bhiwandi, Maharashtra", 19.2813, 73.0483],
        ["Vashi Depot", "Vashi, Navi Mumbai", 19.0771, 72.9986],
        ["Andheri MIDC", "MIDC Andheri East, Mumbai", 19.1197, 72.8897],
        ["Wadala Store", "Wadala, Mumbai", 19.0176, 72.8561],
        ["Mulund Yard", "Mulund West, Mumbai", 19.1726, 72.9425],
    ],
    columns=["Name", "Address", "Lat", "Lng"],
)
SAMPLE = [
    ("Panvel", 18.9894, 73.1175, 30), ("Panvel", 18.9894, 73.1175, 25), ("Kharghar", 19.0470, 73.0690, 20),
    ("Kharghar", 19.0470, 73.0690, 35), ("Kamothe", 19.0170, 73.0990, 15), ("Panvel", 18.9894, 73.1175, 40),
    ("Kamothe", 19.0170, 73.0990, 22), ("Kharghar", 19.0470, 73.0690, 18), ("Panvel", 18.9894, 73.1175, 28),
    ("Thane", 19.2183, 72.9781, 20), ("Thane", 19.2183, 72.9781, 12), ("Andheri", 19.1136, 72.8697, 16),
    ("Dadar", 19.0178, 72.8478, 14), ("Kurla", 19.0726, 72.8845, 10), ("Vashi", 19.0771, 72.9986, 18),
    ("Mulund", 19.1726, 72.9425, 9), ("Kalyan", 19.2437, 73.1355, 24), ("Belapur", 19.0193, 73.0405, 21),
]

# ---------------------------------------------------------------- state
ss = st.session_state
ss.setdefault("fac_df", DEFAULT_FAC.copy())
ss.setdefault("fac_ver", 0)
ss.setdefault("orders", pd.DataFrame(columns=ORDER_COLS))
ss.setdefault("last", None)


# ---------------------------------------------------------------- geocoding
@st.cache_resource
def get_geocoder():
    return Nominatim(user_agent="mba-load-distance-agent/1.0")


@st.cache_data(show_spinner=False, ttl=86400)
def _lookup(query):
    loc = get_geocoder().geocode(query, timeout=10)  # errors are raised, so they are not cached
    return None if loc is None else (loc.latitude, loc.longitude, loc.address)


@st.cache_data(show_spinner=False, ttl=86400)
def _reverse(lat, lng):
    loc = get_geocoder().reverse((lat, lng), timeout=10)
    return loc.address if loc else None


def geocode(text, hint):
    """Return (lat, lng, label) or None. Accepts an address or 'lat, lng'."""
    if text is None or pd.isna(text) or not str(text).strip():
        return None
    text = str(text).strip()
    m = COORD.match(text)
    if m:
        return float(m[1]), float(m[2]), text
    q = f"{text}, {hint}" if hint and hint.lower() not in text.lower() else text
    try:
        return _lookup(q)
    except Exception:
        return None


# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Model settings")
    rate = st.number_input("Transport cost per unit-km (₹)", min_value=0.0, value=2.0, step=0.5)
    factor = st.slider("Road factor", 1.0, 1.8, 1.3, 0.05,
                       help="Distances are straight-line (haversine) multiplied by this factor. "
                            "1.0 = pure straight line, about 1.3 approximates city roads.")
    hint = st.text_input("Search region hint", "Mumbai, India",
                         help="Added to addresses that do not already contain it, so searches stay local.")
    min_saving = st.slider("Suggest a new storage if it saves at least (%)", 1, 20, 3) / 100
    st.caption("Address lookup uses OpenStreetMap Nominatim (free, about 1 request per second). "
               "You can always type coordinates as `19.0470, 73.0690` instead.")

st.title("📦 Load-distance storage agent")
st.write("Enter your storage locations, place orders, and the agent picks the cheapest facility by "
         "**load × distance × cost**. From your order history it then suggests where the next storage should go.")

tab1, tab2, tab3 = st.tabs(["1. Storage locations", "2. Place an order", "3. Network insight"])


# ---------------------------------------------------------------- helpers
def clean_facs(df):
    d = df.copy()
    d["Lat"] = pd.to_numeric(d["Lat"], errors="coerce")
    d["Lng"] = pd.to_numeric(d["Lng"], errors="coerce")
    d = d.dropna(subset=["Lat", "Lng"]).reset_index(drop=True)
    d["Name"] = [n if isinstance(n, str) and n.strip() else f"Storage {i + 1}" for i, n in enumerate(d["Name"])]
    return d


def show_map(facs, orders=None, sug=None, link=None):
    layers, pts_lat, pts_lng = [], list(facs["Lat"]), list(facs["Lng"])
    if orders is not None and len(orders):
        o = orders.copy()
        o["Name"] = o["address"].astype(str) + " (" + o["qty"].astype(str) + " units)"
        o["r"] = 200 + np.sqrt(o["qty"].astype(float)) * 60
        layers.append(pdk.Layer("ScatterplotLayer", o, get_position="[lng, lat]", get_radius="r",
                                get_fill_color=[61, 99, 168, 150], pickable=True, radius_min_pixels=4))
        pts_lat += list(o["lat"]); pts_lng += list(o["lng"])
    if link is not None:
        layers.append(pdk.Layer("LineLayer", link, get_source_position="[og, ol]", get_target_position="[fg, fl]",
                                get_color=[217, 122, 0, 220], get_width=4))
    layers.append(pdk.Layer("ScatterplotLayer", facs, get_position="[Lng, Lat]", get_radius=700,
                            get_fill_color=[15, 107, 92, 255], pickable=True, radius_min_pixels=7))
    layers.append(pdk.Layer("TextLayer", facs, get_position="[Lng, Lat]", get_text="Name", get_size=14,
                            get_color=[15, 107, 92, 255], get_pixel_offset=[0, -18]))
    if sug is not None:
        s = pd.DataFrame([{"Name": "Suggested new storage", "Lat": sug["lat"], "Lng": sug["lng"]}])
        layers.append(pdk.Layer("ScatterplotLayer", s, get_position="[Lng, Lat]", get_radius=900,
                                get_fill_color=[217, 122, 0, 255], pickable=True, radius_min_pixels=9))
        layers.append(pdk.Layer("TextLayer", s, get_position="[Lng, Lat]", get_text="Name", get_size=14,
                                get_color=[217, 122, 0, 255], get_pixel_offset=[0, 20]))
        pts_lat.append(sug["lat"]); pts_lng.append(sug["lng"])
    span = max(max(pts_lat) - min(pts_lat), max(pts_lng) - min(pts_lng), 0.05)
    zoom = float(np.clip(math.log2(360 / (span * 1.8)), 3, 14))
    view = pdk.ViewState(latitude=float(np.mean(pts_lat)), longitude=float(np.mean(pts_lng)), zoom=zoom)
    st.pydeck_chart(pdk.Deck(layers=layers, initial_view_state=view, tooltip={"text": "{Name}"}))
    st.caption("Green: storage facilities. Blue: orders (size = load). Orange: suggested new storage.")


def highlight_best(df):
    best = df["Transport cost (₹)"].idxmin()
    return [["background-color: rgba(15,107,92,0.25); font-weight: 600" if i == best else "" for _ in df.columns]
            for i in df.index]


# ---------------------------------------------------------------- tab 1
with tab1:
    st.subheader("Your storage facilities")
    st.write("Edit the table, add rows with the **+** at the bottom, or delete rows. "
             "Give a name and an address, then press the button to look up the coordinates. "
             "You can also type Lat and Lng directly.")
    edited = st.data_editor(
        ss.fac_df, num_rows="dynamic", key=f"fac_ed_{ss.fac_ver}",
        column_config={
            "Name": st.column_config.TextColumn("Name", required=True),
            "Address": st.column_config.TextColumn("Address or area"),
            "Lat": st.column_config.NumberColumn("Lat", format="%.5f"),
            "Lng": st.column_config.NumberColumn("Lng", format="%.5f"),
        },
    )
    if st.button("Find coordinates from addresses", type="primary"):
        df, failed = edited.copy(), []
        bar = st.progress(0.0, text="Looking up addresses...")
        for n, (i, row) in enumerate(df.iterrows()):
            if isinstance(row["Address"], str) and row["Address"].strip():
                res = geocode(row["Address"], hint)
                if res:
                    df.loc[i, ["Lat", "Lng"]] = [res[0], res[1]]
                else:
                    failed.append(row["Address"])
                time.sleep(1.1)  # Nominatim fair-use limit
            bar.progress((n + 1) / len(df), text="Looking up addresses...")
        ss.fac_df, ss.fac_ver = df.reset_index(drop=True), ss.fac_ver + 1
        ss["fac_failed"] = failed
        st.rerun()
    if ss.get("fac_failed"):
        st.warning("Could not find: " + "; ".join(ss.fac_failed) +
                   ". Make the address more specific or type the coordinates yourself.")
        ss["fac_failed"] = []
    facs = clean_facs(edited)
    if len(facs) < 2:
        st.error("Add at least 2 storage facilities with coordinates to continue.")
    else:
        st.success(f"{len(facs)} storage facilities ready.")
        show_map(facs)

ready = len(facs) >= 2

# ---------------------------------------------------------------- tab 2
with tab2:
    if not ready:
        st.info("Set up at least 2 storage facilities in tab 1 first.")
    else:
        st.subheader("Customer order")
        with st.form("order", clear_on_submit=False):
            c1, c2 = st.columns([3, 1])
            addr = c1.text_input("Customer location", placeholder="e.g. Kharghar Sector 12, or 19.0470, 73.0690")
            qty = c2.number_input("Order quantity (units)", min_value=1.0, value=20.0, step=1.0)
            submitted = st.form_submit_button("Find best storage", type="primary")
        if submitted:
            res = geocode(addr, hint)
            if not res:
                st.error("Location not found, or the lookup service is unreachable. "
                         "Try a more specific address, or type coordinates like `19.0470, 73.0690`.")
            else:
                lat, lng, label = res
                ss.orders = pd.concat(
                    [ss.orders, pd.DataFrame([{"address": addr.strip(), "lat": lat, "lng": lng, "qty": qty}])],
                    ignore_index=True)
                ss.last = {"addr": addr.strip(), "label": label, "lat": lat, "lng": lng, "qty": qty}
        if ss.last:
            L = ss.last
            cmp_df = engine.evaluate_order(L["lat"], L["lng"], L["qty"], facs, rate, factor)
            b = cmp_df.loc[cmp_df["Transport cost (₹)"].idxmin()]
            worst = cmp_df["Transport cost (₹)"].max()
            st.success(f"Best facility: **{b['Facility']}** ({b['Distance (km)']:.1f} km, "
                       f"cost ₹{b['Transport cost (₹)']:,.0f}). Saves ₹{worst - b['Transport cost (₹)']:,.0f} "
                       f"versus the most expensive option.")
            st.caption(f"Matched location: {L['label']} ({L['lat']:.4f}, {L['lng']:.4f})")
            st.dataframe(cmp_df.style.apply(highlight_best, axis=None).format(
                {"Distance (km)": "{:.1f}", "Load (units)": "{:.0f}", "Load x distance": "{:,.0f}",
                 "Transport cost (₹)": "₹{:,.0f}"}), hide_index=True)
            st.bar_chart(cmp_df.set_index("Facility")["Transport cost (₹)"])
            bf = facs[facs["Name"] == b["Facility"]].iloc[0]
            link = pd.DataFrame([{"ol": L["lat"], "og": L["lng"], "fl": bf["Lat"], "fg": bf["Lng"]}])
            show_map(facs, pd.DataFrame([{"address": L["addr"], "lat": L["lat"], "lng": L["lng"], "qty": L["qty"]}]),
                     link=link)

        st.divider()
        st.subheader("Order history")
        cA, cB, cC = st.columns(3)
        if cA.button("Load 18 sample orders"):
            add = pd.DataFrame(SAMPLE, columns=["address", "lat", "lng", "qty"])
            ss.orders = pd.concat([ss.orders, add], ignore_index=True)
            st.rerun()
        if cB.button("Clear all orders"):
            ss.orders, ss.last = pd.DataFrame(columns=ORDER_COLS), None
            st.rerun()
        cC.download_button("Download orders (CSV)", ss.orders.to_csv(index=False), "orders.csv", "text/csv")
        up = st.file_uploader("Upload past orders (CSV with columns: address, qty, and optionally lat, lng)", type="csv")
        if up is not None and st.button("Add uploaded orders"):
            u = pd.read_csv(up)
            u.columns = [c.strip().lower() for c in u.columns]
            if not {"address", "qty"} <= set(u.columns):
                st.error("The CSV needs at least the columns `address` and `qty`.")
            else:
                for c in ("lat", "lng"):
                    if c not in u:
                        u[c] = np.nan
                bar, skipped = st.progress(0.0, text="Processing orders..."), 0
                for n, (i, r) in enumerate(u.iterrows()):
                    if pd.isna(r["lat"]) or pd.isna(r["lng"]):
                        g = geocode(r["address"], hint)
                        time.sleep(1.1)
                        if g:
                            u.loc[i, ["lat", "lng"]] = [g[0], g[1]]
                    bar.progress((n + 1) / len(u))
                good = u.dropna(subset=["lat", "lng", "qty"])[ORDER_COLS]
                skipped = len(u) - len(good)
                ss.orders = pd.concat([ss.orders, good], ignore_index=True)
                st.success(f"Added {len(good)} orders" + (f", skipped {skipped} (location not found)." if skipped else "."))
        st.dataframe(ss.orders, hide_index=True)

# ---------------------------------------------------------------- tab 3
with tab3:
    orders = ss.orders
    if not ready:
        st.info("Set up at least 2 storage facilities in tab 1 first.")
    elif len(orders) == 0:
        st.info("Place some orders (or load the sample orders) in tab 2 to see the network insight.")
    else:
        orders = orders.astype({"lat": float, "lng": float, "qty": float})
        base = engine.total_cost(orders, facs["Lat"], facs["Lng"], rate, factor)
        tot_q = orders["qty"].sum()
        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Orders", len(orders))
        k2.metric("Total load (units)", f"{tot_q:,.0f}")
        k3.metric("Total transport cost", f"₹{base:,.0f}")
        k4.metric("Cost per unit", f"₹{base / tot_q:,.1f}")

        st.subheader("How the current network performs")
        at = engine.assignment_table(orders, facs, rate, factor)
        st.dataframe(at.style.format({"Load (units)": "{:,.0f}", "Load x distance": "{:,.0f}",
                                      "Transport cost (₹)": "₹{:,.0f}"}), hide_index=True)

        st.subheader("Most frequent customer locations")
        freq = (orders.assign(key=orders["address"].str.strip().str.lower())
                .groupby("key").agg(Location=("address", "first"), Orders=("qty", "size"),
                                    Total_units=("qty", "sum")).sort_values(["Orders", "Total_units"], ascending=False)
                .head(10).reset_index(drop=True))
        st.dataframe(freq, hide_index=True)

        st.subheader("Where should the next storage go?")
        if len(orders) < 6:
            st.info(f"The agent needs at least 6 orders to suggest a new location ({len(orders)} so far).")
            show_map(facs, orders)
        else:
            sug = engine.suggest_site(orders, facs, rate, factor, min_saving)
            if sug["recommended"]:
                addr_txt = None
                try:
                    addr_txt = _reverse(round(sug["lat"], 5), round(sug["lng"], 5))
                except Exception:
                    pass
                st.success(f"Suggested new storage near **{sug['lat']:.4f}, {sug['lng']:.4f}**"
                           + (f" ({addr_txt})" if addr_txt else ""))
                m1, m2, m3 = st.columns(3)
                m1.metric("Transport cost now", f"₹{sug['base']:,.0f}")
                m2.metric("With the new storage", f"₹{sug['new']:,.0f}", f"-{sug['saving_pct']:.1f}%", delta_color="inverse")
                m3.metric("Share of load it would serve", f"{sug['share_pct']:.0f}%")
                st.caption("Found with weighted k-means and centre-of-gravity candidates, refined by "
                           "Weiszfeld iterations. Treat it as a search area: check rent, space and road access.")
                if st.button("Add this site to my storage list"):
                    new = pd.DataFrame([{"Name": "Proposed site", "Address": addr_txt or "", "Lat": sug["lat"], "Lng": sug["lng"]}])
                    ss.fac_df = pd.concat([facs[["Name", "Address", "Lat", "Lng"]], new], ignore_index=True)
                    ss.fac_ver += 1
                    st.rerun()
                show_map(facs, orders, sug=sug)
            else:
                st.info(f"Your existing facilities already cover demand well. The best extra site would save only "
                        f"{sug['saving_pct']:.1f}%, below your {min_saving * 100:.0f}% threshold.")
                show_map(facs, orders)
