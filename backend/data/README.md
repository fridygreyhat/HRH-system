# Location data

`tz_locations.csv` — every region, district (council) and ward of the United Republic of Tanzania, loaded by
`python -m backend.seed` (idempotent: existing rows are matched by name and never duplicated).

- Source: Tanzania National Bureau of Statistics administrative gazetteer (2012 census geography), published by
  UN OCHA ROSA on HDX as `cod-ab-tza` (`tza_admgz_20181019.xlsx`), licence CC BY-IGO.
- Dar es Salaam is updated for the 2016 councils: Ubungo and Kigamboni wards were moved out of Kinondoni and Temeke,
  and Pembamnazi ward was added (from the MIT-licensed `Kalebu/mtaa` postcode dataset).
- Districts are named by council as the FHI360 facility list names them (Iringa → Iringa DC, Iringa Urban →
  Iringa MC, Mafinga Township Authority → Mafinga TC, …); migration `f7a2c5e81d34` renames them in existing databases.
  Districts the facility list does not mention keep their 2012 name.
- Councils and wards created after 2012 come from `tz_facilities.csv` where a listed facility needs them (for example
  Mtama DC, Ifakara TC, Mlimba DC, Malinyi DC, Madaba DC, Mbinga TC). Their wards are also still listed under the
  2012 parent council. Add others under Administration → Configuration.

`tz_facilities.csv` — the FHI360 HIV/TB facility list (862 facilities) with region, council, ward, name, HFR
(Health Facility Registry) code and type (PUBLIC, PNP, GOT), loaded by the same seed. A facility is matched by HFR
code, then by name inside its ward, and is never changed once it exists, so administrator edits are kept.

- Source: `facilities.xlsx` from FHI360 (December 2026). Rows listed twice with the same HFR code are kept once.
- Ward spellings that differ from the gazetteer only slightly use the gazetteer ward (Kilimarondo → Kilima Rondo,
  Msanjihili → Msinjahili, Iitola → Litola, …). Luhunga (Mufindi DC) is kept as its own ward.
- 22 facilities had no ward in the source; they are under a ward named "Ward not set" in their council. Move each
  one to its real ward under Administration → Configuration → Facilities.
