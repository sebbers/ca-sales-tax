# Fixtures

Responses recorded from the real services on 2026-12-01, saved unchanged:

| File | Request |
|---|---|
| `sacramento.json` | CDTFA `GetRateByAddress` for 1001 I St, Sacramento 95814 |
| `east_la.json` | CDTFA `GetRateByAddress` for 4801 E 3rd St, Los Angeles 90022 (unincorporated) |
| `fake.json` | CDTFA `GetRateByAddress` for 1 Nowhere Rd, Fakeville 99999 (matched to Bakersfield, "High" confidence) |
| `po_box.json` | CDTFA `GetRateByAddress` for PO Box 123, Sacramento 95812 (HTTP 400) |
| `census_sacramento.json` | Census geographies/address for 1001 I St, Sacramento 95814 |
| `census_east_la.json` | Census geographies/address for 4801 E 3rd St, Los Angeles 90022 |
| `census_fake.json` | Census geographies/address for 1 Nowhere Rd, Fakeville 99999 (no match) |
