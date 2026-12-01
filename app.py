import io
2
import math
3
import re
4
import time
5

6
import altair as alt
7
import numpy as np
8
import pandas as pd
9
import streamlit as st
10
from geopy.geocoders import Nominatim
11



12
import engine
13

14
st.set_page_config(page_title="Load-Distance Storage Agent", page_icon="📦", layout="wide")
15

16
COORD = re.compile(r"^\s*(-?\d{1,2}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*$")
17
ORDER_COLS = ["address", "lat", "lng", "qty"]
18
DEFAULT_FAC = pd.DataFrame(
19
    [
20
        ["Bhiwandi Hub", "Bhiwandi, Maharashtra", 19.2813, 73.0483],
21
        ["Vashi Depot", "Vashi, Navi Mumbai", 19.0771, 72.9986],
22
        ["Andheri MIDC", "MIDC Andheri East, Mumbai", 19.1197, 72.8897],
23
        ["Wadala Store", "Wadala, Mumbai", 19.0176, 72.8561],
24
        ["Mulund Yard", "Mulund West, Mumbai", 19.1726, 72.9425],
25
    ],
26
    columns=["Name", "Address", "Lat", "Lng"],
27
)
28
SAMPLE = [
29
    ("Panvel", 18.9894, 73.1175, 30), ("Panvel", 18.9894, 73.1175, 25), ("Kharghar", 19.0470, 73.0690, 20),
30
    ("Kharghar", 19.0470, 73.0690, 35), ("Kamothe", 19.0170, 73.0990, 15), ("Panvel", 18.9894, 73.1175, 40),
31
    ("Kamothe", 19.0170, 73.0990, 22), ("Kharghar", 19.0470, 73.0690, 18), ("Panvel", 18.9894, 73.1175, 28),
32
    ("Thane", 19.2183, 72.9781, 20), ("Thane", 19.2183, 72.9781, 12), ("Andheri", 19.1136, 72.8697, 16),
33
    ("Dadar", 19.0178, 72.8478, 14), ("Kurla", 19.0726, 72.8845, 10), ("Vashi", 19.0771, 72.9986, 18),
34
    ("Mulund", 19.1726, 72.9425, 9), ("Kalyan", 19.2437, 73.1355, 24), ("Belapur", 19.0193, 73.0405, 21),
35
]
36

37
# ---------------------------------------------------------------- state
38
ss = st.session_state
39
ss.setdefault("fac_df", DEFAULT_FAC.copy())
40
ss.setdefault("fac_ver", 0)
41
ss.setdefault("orders", pd.DataFrame(columns=ORDER_COLS))
42
ss.setdefault("last", None)
43

44

45
# ---------------------------------------------------------------- geocoding
46
@st.cache_resource
47
def get_geocoder():
48
    return Nominatim(user_agent="mba-load-distance-agent/1.0")
49

50

51
@st.cache_data(show_spinner=False, ttl=86400)
52
def _lookup(query):
53
    loc = get_geocoder().geocode(query, timeout=10)  # errors are raised, so they are not cached
54
    return None if loc is None else (loc.latitude, loc.longitude, loc.address)
55

56

57
@st.cache_data(show_spinner=False, ttl=86400)
58
def _reverse(lat, lng):
59
    loc = get_geocoder().reverse((lat, lng), timeout=10)
60
    return loc.address if loc else None
61

62

63
def geocode(text, hint):
64
    """Return (lat, lng, label) or None. Accepts an address or 'lat, lng'."""
65
    if text is None or pd.isna(text) or not str(text).strip():
66
        return None
67
    text = str(text).strip()
68
    m = COORD.match(text)
69
    if m:
70
        return float(m[1]), float(m[2]), text
71
    q = f"{text}, {hint}" if hint and hint.lower() not in text.lower() else text
72
    try:
73
        return _lookup(q)
74
    except Exception:
75
        return None
76

77

78
# ---------------------------------------------------------------- sidebar
79
with st.sidebar:
80
    st.header("Model settings")
81
    rate = st.number_input("Transport cost per unit-km (₹)", min_value=0.0, value=2.0, step=0.5)
82
    factor = st.slider("Road factor", 1.0, 1.8, 1.3, 0.05,
83
                       help="Distances are straight-line (haversine) multiplied by this factor. "
84
                            "1.0 = pure straight line, about 1.3 approximates city roads.")
85
    hint = st.text_input("Search region hint", "Mumbai, India",
86
                         help="Added to addresses that do not already contain it, so searches stay local.")
87
    min_saving = st.slider("Suggest a new storage if it saves at least (%)", 1, 20, 3) / 100
88
    st.caption("Address lookup uses OpenStreetMap Nominatim (free, about 1 request per second). "
89
               "You can always type coordinates as `19.0470, 73.0690` instead.")
90

91
st.title("📦 Load-distance storage agent")
92
st.write("Enter your storage locations, place orders, and the agent picks the cheapest facility by "
93
         "**load × distance × cost**. From your order history it then suggests where the next storage should go.")
94

95
tab1, tab2, tab3 = st.tabs(["1. Storage locations", "2. Place an order", "3. Network insight"])
96

97

98
# ---------------------------------------------------------------- helpers
99
def clean_facs(df):
100
    d = df.copy()
101
    d["Lat"] = pd.to_numeric(d["Lat"], errors="coerce")
102
    d["Lng"] = pd.to_numeric(d["Lng"], errors="coerce")
103
    d = d.dropna(subset=["Lat", "Lng"]).reset_index(drop=True)
104
    d["Name"] = [n if isinstance(n, str) and n.strip() else f"Storage {i + 1}" for i, n in enumerate(d["Name"])]
105
    return d
106

107

108
KIND_COLORS = {
109
    "Storage facility": "#0f6b5c",
110
    "Order": "#3d63a8",
111
    "Suggested new storage": "#d97a00",
112
    "Best facility (latest order)": "#8e44ad",
113
}
114

115

116
def build_map_chart(facs, orders=None, sug=None, link=None):
117
    """Tile-free map drawn with Altair (Vega): works even when map tiles are blocked."""
118
    pts = [{"label": r.Name, "lat": float(r.Lat), "lon": float(r.Lng), "kind": "Storage facility", "size": 420}
119
           for r in facs.itertuples()]
120
    lines = []
121
    if orders is not None and len(orders):
122
        d = engine.distance_matrix(orders["lat"], orders["lng"], facs["Lat"], facs["Lng"], 1.0)
123
        nearest = d.argmin(axis=1)
124
        for r, j in zip(orders.itertuples(), nearest):
125
            pts.append({"label": f"{r.address} ({float(r.qty):g} units)", "lat": float(r.lat), "lon": float(r.lng),
126
                        "kind": "Order", "size": 40 + float(r.qty) * 4})
127
            lines.append({"lat": float(r.lat), "lon": float(r.lng), "lat2": float(facs["Lat"][j]),
128
                          "lon2": float(facs["Lng"][j]), "hot": False})
129
    if link is not None:
130
        for p in pts:
131
            if p["kind"] == "Storage facility" and abs(p["lat"] - link["fl"]) < 1e-9 and abs(p["lon"] - link["fg"]) < 1e-9:
132
                p["kind"] = "Best facility (latest order)"
133
        lines = [dict(l, hot=True) for l in lines]
134
    if sug is not None:
135
        pts.append({"label": "Suggested new storage", "lat": float(sug["lat"]), "lon": float(sug["lng"]),
136
                    "kind": "Suggested new storage", "size": 520})
137
    P = pd.DataFrame(pts)
138
    pad_y = max((P.lat.max() - P.lat.min()) * 0.12, 0.02)
139
    pad_x = max((P.lon.max() - P.lon.min()) * 0.12, 0.02)
140
    x = alt.X("lon:Q", title="Longitude", scale=alt.Scale(domain=[float(P.lon.min() - pad_x), float(P.lon.max() + pad_x)], zero=False))
141
    y = alt.Y("lat:Q", title="Latitude", scale=alt.Scale(domain=[float(P.lat.min() - pad_y), float(P.lat.max() + pad_y)], zero=False))
142
    col = alt.Color("kind:N", title=None, scale=alt.Scale(domain=list(KIND_COLORS), range=list(KIND_COLORS.values())))
143
    layers = []
144
    if lines:
145
        layers.append(alt.Chart(pd.DataFrame(lines)).mark_rule(strokeWidth=1.2).encode(
146
            x=x, y=y, x2="lon2:Q", y2="lat2:Q",
147
            opacity=alt.condition("datum.hot", alt.value(0.9), alt.value(0.22)),
148
            color=alt.value("#8e44ad")))
149
    layers.append(alt.Chart(P).mark_circle(opacity=0.85).encode(
150
        x=x, y=y, color=col, size=alt.Size("size:Q", scale=None, legend=None),
151
        tooltip=["label", "kind", alt.Tooltip("lat:Q", format=".4f"), alt.Tooltip("lon:Q", format=".4f")]))
152
    L = P[P["kind"] != "Order"]
153
    layers.append(alt.Chart(L).mark_text(dy=-14, fontSize=12, fontWeight="bold").encode(
154
        x=x, y=y, text="label:N", color=alt.Color("kind:N", legend=None, scale=alt.Scale(
155
            domain=list(KIND_COLORS), range=list(KIND_COLORS.values())))))
156
    return alt.layer(*layers).properties(height=430).interactive()
157

158

159
def show_map(facs, orders=None, sug=None, link=None):
160
    chart = build_map_chart(facs, orders, sug, link)
161
    try:
162
        st.altair_chart(chart, use_container_width=True)
163
    except TypeError:
164
        st.altair_chart(chart)
165
    st.caption("Schematic map drawn from coordinates (no map tiles needed). Bigger blue dot = larger order; "
166
               "thin lines join each order to its cheapest facility.")
167
    with st.expander("Street map (only works if your browser can load map tiles)"):
168
        rows = [{"lat": float(r.Lat), "lon": float(r.Lng)} for r in facs.itertuples()]
169
        if orders is not None and len(orders):
170
            rows += [{"lat": float(r.lat), "lon": float(r.lng)} for r in orders.itertuples()]
171
        if sug is not None:
172
            rows.append({"lat": float(sug["lat"]), "lon": float(sug["lng"])})
173
        st.map(pd.DataFrame(rows))
174
    with st.expander("Show coordinates"):
175
        st.dataframe(facs[["Name", "Lat", "Lng"]], hide_index=True)
176
        if sug is not None:
177
            st.write(f"Suggested new storage: {sug['lat']:.5f}, {sug['lng']:.5f}")
178

179

180
def highlight_best(df):
181
    best = df["Transport cost (₹)"].idxmin()
182
    return [["background-color: rgba(15,107,92,0.25); font-weight: 600" if i == best else "" for _ in df.columns]
183
            for i in df.index]
184

185

186
# ---------------------------------------------------------------- tab 1
187
with tab1:
188
    st.subheader("Your storage facilities")
189
    st.write("Edit the table, add rows with the **+** at the bottom, or delete rows. "
190
             "Give a name and an address, then press the button to look up the coordinates. "
191
             "You can also type Lat and Lng directly.")
192
    edited = st.data_editor(
193
        ss.fac_df, num_rows="dynamic", key=f"fac_ed_{ss.fac_ver}",
194
        column_config={
195
            "Name": st.column_config.TextColumn("Name", required=True),
196
            "Address": st.column_config.TextColumn("Address or area"),
197
            "Lat": st.column_config.NumberColumn("Lat", format="%.5f"),
198
            "Lng": st.column_config.NumberColumn("Lng", format="%.5f"),
199
        },
200
    )
201
    if st.button("Find coordinates from addresses", type="primary"):
202
        df, failed = edited.copy(), []
203
        bar = st.progress(0.0, text="Looking up addresses...")
204
        for n, (i, row) in enumerate(df.iterrows()):
205
            if isinstance(row["Address"], str) and row["Address"].strip():
206
                res = geocode(row["Address"], hint)
207
                if res:
208
                    df.loc[i, ["Lat", "Lng"]] = [res[0], res[1]]
209
                else:
210
                    failed.append(row["Address"])
211
                time.sleep(1.1)  # Nominatim fair-use limit
212
            bar.progress((n + 1) / len(df), text="Looking up addresses...")
213
        ss.fac_df, ss.fac_ver = df.reset_index(drop=True), ss.fac_ver + 1
214
        ss["fac_failed"] = failed
215
        st.rerun()
216
    if ss.get("fac_failed"):
217
        st.warning("Could not find: " + "; ".join(ss.fac_failed) +
218
                   ". Make the address more specific or type the coordinates yourself.")
219
        ss["fac_failed"] = []
220
    facs = clean_facs(edited)
221
    if len(facs) < 2:
222
        st.error("Add at least 2 storage facilities with coordinates to continue.")
223
    else:
224
        st.success(f"{len(facs)} storage facilities ready.")
225
        show_map(facs)
226

227
ready = len(facs) >= 2
228

229
# ---------------------------------------------------------------- tab 2
230
with tab2:
231
    if not ready:
232
        st.info("Set up at least 2 storage facilities in tab 1 first.")
233
    else:
234
        st.subheader("Customer order")
235
        with st.form("order", clear_on_submit=False):
236
            c1, c2 = st.columns([3, 1])
237
            addr = c1.text_input("Customer location", placeholder="e.g. Kharghar Sector 12, or 19.0470, 73.0690")
238
            qty = c2.number_input("Order quantity (units)", min_value=1.0, value=20.0, step=1.0)
239
            submitted = st.form_submit_button("Find best storage", type="primary")
240
        if submitted:
241
            res = geocode(addr, hint)
242
            if not res:
243
                st.error("Location not found, or the lookup service is unreachable. "
244
                         "Try a more specific address, or type coordinates like `19.0470, 73.0690`.")
245
            else:
246
                lat, lng, label = res
247
                ss.orders = pd.concat(
248
                    [ss.orders, pd.DataFrame([{"address": addr.strip(), "lat": lat, "lng": lng, "qty": qty}])],
249
                    ignore_index=True)
250
                ss.last = {"addr": addr.strip(), "label": label, "lat": lat, "lng": lng, "qty": qty}
251
        if ss.last:
252
            L = ss.last
253
            cmp_df = engine.evaluate_order(L["lat"], L["lng"], L["qty"], facs, rate, factor)
254
            b = cmp_df.loc[cmp_df["Transport cost (₹)"].idxmin()]
255
            worst = cmp_df["Transport cost (₹)"].max()
256
            st.success(f"Best facility: **{b['Facility']}** ({b['Distance (km)']:.1f} km, "
257
                       f"cost ₹{b['Transport cost (₹)']:,.0f}). Saves ₹{worst - b['Transport cost (₹)']:,.0f} "
258
                       f"versus the most expensive option.")
259
            st.caption(f"Matched location: {L['label']} ({L['lat']:.4f}, {L['lng']:.4f})")
260
            st.dataframe(cmp_df.style.apply(highlight_best, axis=None).format(
261
                {"Distance (km)": "{:.1f}", "Load (units)": "{:.0f}", "Load x distance": "{:,.0f}",
262
                 "Transport cost (₹)": "₹{:,.0f}"}), hide_index=True)
263
            st.bar_chart(cmp_df.set_index("Facility")["Transport cost (₹)"])
264
            bf = facs[facs["Name"] == b["Facility"]].iloc[0]
265
            link = {"fl": bf["Lat"], "fg": bf["Lng"]}
266
            show_map(facs, pd.DataFrame([{"address": L["addr"], "lat": L["lat"], "lng": L["lng"], "qty": L["qty"]}]),
267
                     link=link)
268

269
        st.divider()
270
        st.subheader("Order history")
271
        cA, cB, cC = st.columns(3)
272
        if cA.button("Load 18 sample orders"):
273
            add = pd.DataFrame(SAMPLE, columns=["address", "lat", "lng", "qty"])
274
            ss.orders = pd.concat([ss.orders, add], ignore_index=True)
275
            st.rerun()
276
        if cB.button("Clear all orders"):
277
            ss.orders, ss.last = pd.DataFrame(columns=ORDER_COLS), None
278
            st.rerun()
279
        cC.download_button("Download orders (CSV)", ss.orders.to_csv(index=False), "orders.csv", "text/csv")
280
        up = st.file_uploader("Upload past orders (CSV with columns: address, qty, and optionally lat, lng)", type="csv")
281
        if up is not None and st.button("Add uploaded orders"):
282
            u = pd.read_csv(up)
283
            u.columns = [c.strip().lower() for c in u.columns]
284
            if not {"address", "qty"} <= set(u.columns):
285
                st.error("The CSV needs at least the columns `address` and `qty`.")
286
            else:
287
                for c in ("lat", "lng"):
288
                    if c not in u:
289
                        u[c] = np.nan
290
                bar, skipped = st.progress(0.0, text="Processing orders..."), 0
291
                for n, (i, r) in enumerate(u.iterrows()):
292
                    if pd.isna(r["lat"]) or pd.isna(r["lng"]):
293
                        g = geocode(r["address"], hint)
294
                        time.sleep(1.1)
295
                        if g:
296
                            u.loc[i, ["lat", "lng"]] = [g[0], g[1]]
297
                    bar.progress((n + 1) / len(u))
298
                good = u.dropna(subset=["lat", "lng", "qty"])[ORDER_COLS]
299
                skipped = len(u) - len(good)
300
                ss.orders = pd.concat([ss.orders, good], ignore_index=True)
301
                st.success(f"Added {len(good)} orders" + (f", skipped {skipped} (location not found)." if skipped else "."))
302
        st.dataframe(ss.orders, hide_index=True)
303

304
# ---------------------------------------------------------------- tab 3
305
with tab3:
306
    orders = ss.orders
307
    if not ready:
308
        st.info("Set up at least 2 storage facilities in tab 1 first.")
309
    elif len(orders) == 0:
310
        st.info("Place some orders (or load the sample orders) in tab 2 to see the network insight.")
311
    else:
312
        orders = orders.astype({"lat": float, "lng": float, "qty": float})
313
        base = engine.total_cost(orders, facs["Lat"], facs["Lng"], rate, factor)
314
        tot_q = orders["qty"].sum()
315
        k1, k2, k3, k4 = st.columns(4)
316
        k1.metric("Orders", len(orders))
317
        k2.metric("Total load (units)", f"{tot_q:,.0f}")
318
        k3.metric("Total transport cost", f"₹{base:,.0f}")
319
        k4.metric("Cost per unit", f"₹{base / tot_q:,.1f}")
320

321
        st.subheader("How the current network performs")
322
        at = engine.assignment_table(orders, facs, rate, factor)
323
        st.dataframe(at.style.format({"Load (units)": "{:,.0f}", "Load x distance": "{:,.0f}",
324
                                      "Transport cost (₹)": "₹{:,.0f}"}), hide_index=True)
325

326
        st.subheader("Most frequent customer locations")
327
        freq = (orders.assign(key=orders["address"].str.strip().str.lower())
328
                .groupby("key").agg(Location=("address", "first"), Orders=("qty", "size"),
329
                                    Total_units=("qty", "sum")).sort_values(["Orders", "Total_units"], ascending=False)
330
                .head(10).reset_index(drop=True))
331
        st.dataframe(freq, hide_index=True)
332

333
        st.subheader("Where should the next storage go?")
334
        if len(orders) < 6:
335
            st.info(f"The agent needs at least 6 orders to suggest a new location ({len(orders)} so far).")
336
            show_map(facs, orders)
337
        else:
338
            sug = engine.suggest_site(orders, facs, rate, factor, min_saving)
339
            if sug["recommended"]:
340
                addr_txt = None
341
                try:
342
                    addr_txt = _reverse(round(sug["lat"], 5), round(sug["lng"], 5))
343
                except Exception:
344
                    pass
345
                st.success(f"Suggested new storage near **{sug['lat']:.4f}, {sug['lng']:.4f}**"
346
                           + (f" ({addr_txt})" if addr_txt else ""))
347
                m1, m2, m3 = st.columns(3)
348
                m1.metric("Transport cost now", f"₹{sug['base']:,.0f}")
349
                m2.metric("With the new storage", f"₹{sug['new']:,.0f}", f"-{sug['saving_pct']:.1f}%", delta_color="inverse")
350
                m3.metric("Share of load it would serve", f"{sug['share_pct']:.0f}%")
351
                st.caption("Found with weighted k-means and centre-of-gravity candidates, refined by "
352
                           "Weiszfeld iterations. Treat it as a search area: check rent, space and road access.")
353
                if st.button("Add this site to my storage list"):
354
                    new = pd.DataFrame([{"Name": "Proposed site", "Address": addr_txt or "", "Lat": sug["lat"], "Lng": sug["lng"]}])
355
                    ss.fac_df = pd.concat([facs[["Name", "Address", "Lat", "Lng"]], new], ignore_index=True)
356
                    ss.fac_ver += 1
357
                    st.rerun()
358
                show_map(facs, orders, sug=sug)
359
            else:
360
                st.info(f"Your existing facilities already cover demand well. The best extra site would save only "
361
                        f"{sug['saving_pct']:.1f}%, below your {min_saving * 100:.0f}% threshold.")
362
                show_map(facs, orders)
363
