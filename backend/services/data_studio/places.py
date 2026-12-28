"""Countries, for the map chart (spec §3.4: places → map).

A report that groups by a country (a field of the `place` kind) can be drawn as a map. There is no map service and no
map data file here, so each country is a point at its middle, to about two degrees: a bubble map. A value is read as a
two-letter code, a three-letter code or a name (the usual variants of the common ones); a value that is none of those
is listed as not placed and is never guessed.
"""
from __future__ import annotations

import re
from typing import Any

# iso2, iso3, name, latitude, longitude
_ROWS = """
AF AFG Afghanistan 33.9 67.7|AL ALB Albania 41.2 20.2|DZ DZA Algeria 28.0 1.7|AD AND Andorra 42.5 1.5|AO AGO Angola -11.2 17.9
AG ATG Antigua and Barbuda 17.1 -61.8|AR ARG Argentina -38.4 -63.6|AM ARM Armenia 40.1 45.0|AU AUS Australia -25.3 133.8|AT AUT Austria 47.5 14.6
AZ AZE Azerbaijan 40.1 47.6|BS BHS Bahamas 25.0 -77.4|BH BHR Bahrain 26.0 50.6|BD BGD Bangladesh 23.7 90.4|BB BRB Barbados 13.2 -59.5
BY BLR Belarus 53.7 27.9|BE BEL Belgium 50.5 4.5|BZ BLZ Belize 17.2 -88.5|BJ BEN Benin 9.3 2.3|BT BTN Bhutan 27.5 90.4
BO BOL Bolivia -16.3 -63.6|BA BIH Bosnia and Herzegovina 43.9 17.7|BW BWA Botswana -22.3 24.7|BR BRA Brazil -14.2 -51.9|BN BRN Brunei 4.5 114.7
BG BGR Bulgaria 42.7 25.5|BF BFA Burkina Faso 12.2 -1.6|BI BDI Burundi -3.4 29.9|CV CPV Cabo Verde 16.0 -24.0|KH KHM Cambodia 12.6 104.9
CM CMR Cameroon 7.4 12.4|CA CAN Canada 56.1 -106.3|CF CAF Central African Republic 6.6 20.9|TD TCD Chad 15.5 18.7|CL CHL Chile -35.7 -71.5
CN CHN China 35.9 104.2|CO COL Colombia 4.6 -74.3|KM COM Comoros -11.9 43.9|CG COG Congo -0.2 15.8|CD COD Democratic Republic of the Congo -4.0 21.8
CR CRI Costa Rica 9.7 -83.8|CI CIV Cote d'Ivoire 7.5 -5.5|HR HRV Croatia 45.1 15.2|CU CUB Cuba 21.5 -77.8|CY CYP Cyprus 35.1 33.4
CZ CZE Czechia 49.8 15.5|DK DNK Denmark 56.3 9.5|DJ DJI Djibouti 11.8 42.6|DM DMA Dominica 15.4 -61.4|DO DOM Dominican Republic 18.7 -70.2
EC ECU Ecuador -1.8 -78.2|EG EGY Egypt 26.8 30.8|SV SLV El Salvador 13.8 -88.9|GQ GNQ Equatorial Guinea 1.7 10.3|ER ERI Eritrea 15.2 39.8
EE EST Estonia 58.6 25.0|SZ SWZ Eswatini -26.5 31.5|ET ETH Ethiopia 9.1 40.5|FJ FJI Fiji -17.7 178.1|FI FIN Finland 61.9 25.7
FR FRA France 46.2 2.2|GA GAB Gabon -0.8 11.6|GM GMB Gambia 13.4 -15.3|GE GEO Georgia 42.3 43.4|DE DEU Germany 51.2 10.5
GH GHA Ghana 7.9 -1.0|GR GRC Greece 39.1 21.8|GD GRD Grenada 12.1 -61.7|GT GTM Guatemala 15.8 -90.2|GN GIN Guinea 9.9 -9.7
GW GNB Guinea-Bissau 11.8 -15.2|GY GUY Guyana 4.9 -58.9|HT HTI Haiti 18.9 -72.3|HN HND Honduras 15.2 -86.2|HK HKG Hong Kong 22.4 114.1
HU HUN Hungary 47.2 19.5|IS ISL Iceland 64.9 -19.0|IN IND India 20.6 78.9|ID IDN Indonesia -0.8 113.9|IR IRN Iran 32.4 53.7
IQ IRQ Iraq 33.2 43.7|IE IRL Ireland 53.4 -8.2|IL ISR Israel 31.0 34.9|IT ITA Italy 41.9 12.6|JM JAM Jamaica 18.1 -77.3
JP JPN Japan 36.2 138.3|JO JOR Jordan 30.6 36.2|KZ KAZ Kazakhstan 48.0 66.9|KE KEN Kenya -0.0 37.9|KI KIR Kiribati 1.9 -157.4
KW KWT Kuwait 29.3 47.5|KG KGZ Kyrgyzstan 41.2 74.8|LA LAO Laos 19.9 102.5|LV LVA Latvia 56.9 24.6|LB LBN Lebanon 33.9 35.9
LS LSO Lesotho -29.6 28.2|LR LBR Liberia 6.4 -9.4|LY LBY Libya 26.3 17.2|LI LIE Liechtenstein 47.2 9.6|LT LTU Lithuania 55.2 23.9
LU LUX Luxembourg 49.8 6.1|MO MAC Macao 22.2 113.5|MG MDG Madagascar -18.8 46.9|MW MWI Malawi -13.3 34.3|MY MYS Malaysia 4.2 102.0
MV MDV Maldives 3.2 73.2|ML MLI Mali 17.6 -4.0|MT MLT Malta 35.9 14.4|MH MHL Marshall Islands 7.1 171.2|MR MRT Mauritania 21.0 -10.9
MU MUS Mauritius -20.3 57.6|MX MEX Mexico 23.6 -102.6|FM FSM Micronesia 7.4 150.6|MD MDA Moldova 47.4 28.4|MC MCO Monaco 43.7 7.4
MN MNG Mongolia 46.9 103.8|ME MNE Montenegro 42.7 19.4|MA MAR Morocco 31.8 -7.1|MZ MOZ Mozambique -18.7 35.5|MM MMR Myanmar 21.9 95.96
NA NAM Namibia -22.96 18.5|NR NRU Nauru -0.5 166.9|NP NPL Nepal 28.4 84.1|NL NLD Netherlands 52.1 5.3|NZ NZL New Zealand -40.9 174.9
NI NIC Nicaragua 12.9 -85.2|NE NER Niger 17.6 8.1|NG NGA Nigeria 9.1 8.7|KP PRK North Korea 40.3 127.5|MK MKD North Macedonia 41.6 21.7
NO NOR Norway 60.5 8.5|OM OMN Oman 21.5 55.9|PK PAK Pakistan 30.4 69.3|PW PLW Palau 7.5 134.6|PS PSE Palestine 31.95 35.2
PA PAN Panama 8.5 -80.8|PG PNG Papua New Guinea -6.3 143.96|PY PRY Paraguay -23.4 -58.4|PE PER Peru -9.2 -75.0|PH PHL Philippines 12.9 121.8
PL POL Poland 51.9 19.1|PT PRT Portugal 39.4 -8.2|PR PRI Puerto Rico 18.2 -66.6|QA QAT Qatar 25.4 51.2|RO ROU Romania 45.9 24.97
RU RUS Russia 61.5 105.3|RW RWA Rwanda -1.9 29.9|KN KNA Saint Kitts and Nevis 17.4 -62.8|LC LCA Saint Lucia 13.9 -60.98|VC VCT Saint Vincent and the Grenadines 12.98 -61.3
WS WSM Samoa -13.8 -172.1|SM SMR San Marino 43.9 12.5|ST STP Sao Tome and Principe 0.2 6.6|SA SAU Saudi Arabia 23.9 45.1|SN SEN Senegal 14.5 -14.5
RS SRB Serbia 44.0 21.0|SC SYC Seychelles -4.7 55.5|SL SLE Sierra Leone 8.5 -11.8|SG SGP Singapore 1.35 103.8|SK SVK Slovakia 48.7 19.7
SI SVN Slovenia 46.2 14.995|SB SLB Solomon Islands -9.6 160.2|SO SOM Somalia 5.2 46.2|ZA ZAF South Africa -30.6 22.9|KR KOR South Korea 35.9 127.8
SS SSD South Sudan 6.9 31.3|ES ESP Spain 40.5 -3.7|LK LKA Sri Lanka 7.9 80.8|SD SDN Sudan 12.9 30.2|SR SUR Suriname 3.9 -56.0
SE SWE Sweden 60.1 18.6|CH CHE Switzerland 46.8 8.2|SY SYR Syria 34.8 38.996|TW TWN Taiwan 23.7 121.0|TJ TJK Tajikistan 38.9 71.3
TZ TZA Tanzania -6.4 34.9|TH THA Thailand 15.9 100.99|TL TLS Timor-Leste -8.9 125.7|TG TGO Togo 8.6 0.8|TO TON Tonga -21.2 -175.2
TT TTO Trinidad and Tobago 10.7 -61.2|TN TUN Tunisia 33.9 9.5|TR TUR Turkey 38.96 35.2|TM TKM Turkmenistan 38.97 59.6|TV TUV Tuvalu -7.1 177.6
UG UGA Uganda 1.4 32.3|UA UKR Ukraine 48.4 31.2|AE ARE United Arab Emirates 23.4 53.8|GB GBR United Kingdom 55.4 -3.4|US USA United States 37.1 -95.7
UY URY Uruguay -32.5 -55.8|UZ UZB Uzbekistan 41.4 64.6|VU VUT Vanuatu -15.4 166.96|VA VAT Vatican City 41.9 12.5|VE VEN Venezuela 6.4 -66.6
VN VNM Vietnam 14.1 108.3|YE YEM Yemen 15.6 48.5|ZM ZMB Zambia -13.1 27.8|ZW ZWE Zimbabwe -19.0 29.2|XK XKX Kosovo 42.6 20.9
"""

#: Usual other ways to write the common ones.
_ALIASES = {
    "usa": "US", "u.s.": "US", "u.s.a.": "US", "us": "US", "united states of america": "US", "america": "US",
    "uk": "GB", "u.k.": "GB", "great britain": "GB", "britain": "GB", "england": "GB", "scotland": "GB", "wales": "GB",
    "uae": "AE", "emirates": "AE", "russian federation": "RU", "south korea": "KR", "republic of korea": "KR", "korea": "KR",
    "north korea": "KP", "czech republic": "CZ", "ivory coast": "CI", "cote divoire": "CI", "côte d'ivoire": "CI",
    "turkiye": "TR", "türkiye": "TR", "holland": "NL", "the netherlands": "NL", "burma": "MM", "swaziland": "SZ",
    "cape verde": "CV", "east timor": "TL", "vietnam": "VN", "viet nam": "VN", "laos": "LA", "lao pdr": "LA", "syria": "SY",
    "iran": "IR", "islamic republic of iran": "IR", "drc": "CD", "dr congo": "CD", "congo-kinshasa": "CD", "congo (kinshasa)": "CD",
    "republic of the congo": "CG", "congo-brazzaville": "CG", "taiwan, province of china": "TW", "macau": "MO",
    "bosnia": "BA", "macedonia": "MK", "palestinian territories": "PS", "state of palestine": "PS", "brunei darussalam": "BN",
    "saint kitts": "KN", "st kitts and nevis": "KN", "saint lucia": "LC", "st lucia": "LC", "vatican": "VA", "holy see": "VA",
}


def _plain(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "").strip().lower().replace("&", "and"))


def _build() -> tuple[dict[str, tuple[str, str, float, float]], dict[str, str]]:
    by_code: dict[str, tuple[str, str, float, float]] = {}
    index: dict[str, str] = {}
    for row in _ROWS.replace("\n", "|").split("|"):
        row = row.strip()
        if not row:
            continue
        parts = row.split(" ")
        iso2, iso3, lat, lng = parts[0], parts[1], float(parts[-2]), float(parts[-1])
        name = " ".join(parts[2:-2])
        by_code[iso2] = (name, iso3, lat, lng)
        for k in (iso2.lower(), iso3.lower(), _plain(name)):
            index[k] = iso2
    for alias, code in _ALIASES.items():
        index[_plain(alias)] = code
    return by_code, index


BY_CODE, _INDEX = _build()


def find(value: Any) -> str | None:
    """The two-letter code a value stands for, or None."""
    return _INDEX.get(_plain(value))


def locate(columns: list[dict[str, Any]], rows: list[list[Any]]) -> dict[str, Any]:
    """The report's rows as points on the map: one per country, carrying the first measure; values that are not a
    country are listed, not guessed. Two values for the same country (`US` and `United States`) add together."""
    dims = [i for i, c in enumerate(columns) if c.get("role") == "dimension"]
    meas = [i for i, c in enumerate(columns) if c.get("role") == "measure"]
    if len(dims) != 1 or not meas:
        return {"points": [], "unplaced": []}
    d, m = dims[0], meas[0]
    points: dict[str, dict[str, Any]] = {}
    unplaced: list[str] = []
    for row in rows:
        code = find(row[d])
        v = row[m]
        if code is None:
            if row[d] not in (None, "", "(none)"):
                unplaced.append(str(row[d]))
            continue
        name, iso3, lat, lng = BY_CODE[code]
        p = points.setdefault(code, {"code": code, "name": name, "lat": lat, "lng": lng, "value": 0, "values": []})
        if row[d] not in p["values"]:
            p["values"].append(row[d])          # the data's own spellings of this country, so a click picks them all
        if isinstance(v, (int, float)):
            p["value"] += v
    return {"points": sorted(points.values(), key=lambda p: -p["value"]), "unplaced": unplaced[:20]}
