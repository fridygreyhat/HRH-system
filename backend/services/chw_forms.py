"""CHW daily reporting and Services, kept separate from legacy templates."""
from copy import deepcopy


CHW_GROUPS = [
    {"key": "hiv", "label_en": "HIV testing and linkage", "label_sw": "VVU na uunganishaji wa huduma",
     "color": "teal", "fields": ["chw_hiv_counselled", "chw_hiv_eligible", "chw_hiv_positive",
                                "chw_hiv_linked_art", "chw_art_escort_referrals", "chw_lcm_enrollments"]},
    {"key": "tb", "label_en": "TB screening", "label_sw": "Uchunguzi wa TB",
     "color": "amber", "fields": ["chw_tb_screened", "chw_tb_symptomatic"]},
    {"key": "appointments", "label_en": "Appointment follow-up", "label_sw": "Ufuatiliaji wa miadi",
     "color": "blue", "fields": ["chw_appointment_calls", "chw_appointments_attended", "chw_missap_followups"]},
    {"key": "laboratory", "label_en": "HVL / DBS follow-up", "label_sw": "Ufuatiliaji wa HVL / DBS",
     "color": "violet", "fields": ["chw_hvl_followups", "chw_dbs_followups"]},
    {"key": "self_testing", "label_en": "HIV self-testing", "label_sw": "Kujipima VVU",
     "color": "rose", "fields": ["chw_self_tests_distributed"]},
]

CHW_SERVICE_FIELDS = [
    ("chw_special_clinic_expected", "Expected Client Attendees", "Wateja waliotarajiwa kuhudhuria"),
    ("chw_special_clinic_served", "Clients attended and served", "Wateja waliohudhuria na kuhudumiwa"),
]

CHW_TB_CONTACT_FIELDS = [
    ("chw_tb_contacts_listed", "TB Case Contacts Listed (Household and close contacts of the TB client)",
     "Watu wa kaya na watu wa karibu wa mteja wa TB walioorodheshwa"),
    ("chw_tb_contacts_screened", "TB Contacts Reached and Screened for TB",
     "Watu waliokuwa karibu na mteja wa TB waliofikiwa na kuchunguzwa TB"),
    ("chw_tb_contacts_presumptive", "Presumptive TB Contacts Identified",
     "Watu waliokuwa karibu na mteja wa TB waliotambuliwa kuwa na dalili za TB"),
    ("chw_tb_contact_samples_transported", "Samples collected and transported for TB confirmation/Investigation",
     "Sampuli zilizokusanywa na kusafirishwa kwa uchunguzi au uthibitisho wa TB"),
    ("chw_tb_contacts_started_referred", "TB Cases Diagnosed and Started/Referred for TB Treatment",
     "Wagonjwa waliothibitishwa kuwa na TB na kuanzishiwa au kupewa rufaa ya matibabu"),
]


# Community TB activities (Shughuli za TB za jamii): a Services day for CHWs placed in a community area, not at a
# facility. The Swahili wording is FHI360's own list; the English follows it.
COMMUNITY_TB_KEY = "chw_community_tb"
CHW_COMMUNITY_TB_FIELDS = [
    ("chw_ctb_education_sessions",
     "TB education meetings or sessions held (public meetings, community groups or door-to-door campaigns to raise awareness and reduce TB stigma)",
     "Idadi ya mikutano au vipindi vya elimu kuhusu kifua kikuu, mikutano ya hadhara, vikundi vya kijamii, au kampeni za nyumba kwa nyumba zilizofanywa kuongeza uelewa na kupunguza unyanyapaa dhidi ya kifua kikuu"),
    ("chw_ctb_people_educated",
     "People reached with TB education on symptoms, prevention, testing and access to treatment",
     "Idadi ya wateja waliofikiwa na elimu ya kifua kikuu kuhusu dalili, kinga, upimaji na upatikanaji wa tiba kwa njia ya uhamasishaji kwenye jamii"),
    ("chw_ctb_screened_referred", "People given initial TB screening and referred",
     "Idadi ya watu waliofanyiwa uchunguzi wa awali (screening) na kupewa rufaa"),
    ("chw_ctb_presumptive_referred", "Presumptive TB clients referred to a health facility",
     "Idadi ya washukiwa wa kifua kikuu waliopewa rufaa kwenda kituo cha afya"),
    ("chw_ctb_sputum_samples", "Sputum sample containers collected and sent to a health facility",
     "Idadi ya vikasha vya sampuli ya makohozi vilivyokusanywa na vimefanyiwa mchakato wa kupelekwa kituo cha afya"),
    ("chw_ctb_presumptive_tested", "Presumptive TB clients who reached the facility and were tested for TB",
     "Idadi ya wahisiwa waliofika kituoni na kupimwa kifua kikuu"),
    ("chw_ctb_tested_after_referral", "People tested for TB after referral",
     "Idadi ya watu waliopimwa TB baada ya kupewa rufaa"),
    ("chw_ctb_confirmed", "People confirmed to have TB", "Idadi ya watu waliothibitishwa kuwa na TB"),
    ("chw_ctb_dots_followed", "TB patients followed up and supervised on home treatment (DOTS)",
     "Idadi ya wagonjwa wanaofuatiliwa na kusimamiwa matibabu nyumbani (DOTS)"),
    ("chw_ctb_interrupted_returned", "Clients who interrupted treatment, traced and returned to the facility",
     "Idadi ya wateja waliokatiza matibabu na waliotafutwa na kurudishwa kituoni"),
    ("chw_ctb_contacts_tpt",
     "Close contacts screened and given TB preventive therapy (TPT): children under 5 and others living with a TB patient",
     "Idadi ya watu wa karibu (contacts tracing) waliochunguzwa na kupewa kinga (TPT): watoto wa chini ya miaka 5 na watu wengine wanaoishi nyumba moja na mgonjwa wa kifua kikuu waliofanyiwa uchunguzi na kuanzishiwa tiba kinga"),
    ("chw_ctb_high_risk_screened", "People in high-risk groups reached with screening (enclosed settings)",
     "Idadi ya watu walio kwenye makundi hatarishi waliofikiwa kwa uchunguzi (enclosed settings)"),
]
CHW_COMMUNITY_TB_GROUPS = [
    {"key": "ctb_sensitization", "label_en": "Community sensitization", "label_sw": "Kutoa elimu na uhamasishaji wa jamii",
     "color": "teal", "fields": ["chw_ctb_education_sessions", "chw_ctb_people_educated"]},
    {"key": "ctb_detection", "label_en": "Case detection and referral", "label_sw": "Utambuzi wa washukiwa na rufaa",
     "color": "amber", "fields": ["chw_ctb_screened_referred", "chw_ctb_presumptive_referred", "chw_ctb_sputum_samples",
                                  "chw_ctb_presumptive_tested", "chw_ctb_tested_after_referral", "chw_ctb_confirmed"]},
    {"key": "ctb_treatment", "label_en": "Treatment adherence and prevention", "label_sw": "Ufuatiliaji wa matibabu na kinga",
     "color": "blue", "fields": ["chw_ctb_dots_followed", "chw_ctb_interrupted_returned", "chw_ctb_contacts_tpt",
                                 "chw_ctb_high_risk_screened"]},
]
# Flagged for reviewers (not refused) when a later step counts more people than the step before it.
CHW_COMMUNITY_TB_CASCADES = [
    ("chw_ctb_presumptive_referred", "chw_ctb_screened_referred", "More people referred than screened"),
    ("chw_ctb_presumptive_tested", "chw_ctb_presumptive_referred", "More presumptive clients tested at the facility than referred"),
    ("chw_ctb_tested_after_referral", "chw_ctb_presumptive_referred", "More people tested after referral than referred"),
    ("chw_ctb_confirmed", "chw_ctb_tested_after_referral", "More people confirmed with TB than tested"),
]


def community_tb(activity) -> bool:
    """The Community TB activity itself or a region's priced copy of it."""
    return COMMUNITY_TB_KEY in (activity.get("key"), activity.get("source_key"))


def chw_builtins(fields, cadre_id):
    fields = deepcopy(fields)
    # These are first-class catalog definitions, including on existing installs
    # whose seeded cadre_form_fields predate this service. No startup DB writes.
    for sort_order, (key, en, sw) in [*enumerate(CHW_TB_CONTACT_FIELDS, start=210), *enumerate(CHW_COMMUNITY_TB_FIELDS, start=230)]:
        fields.setdefault(key, {
            "key": key, "label_en": en, "label_sw": sw, "field_type": "INTEGER",
            "sort_order": sort_order, "is_active": True,
        })
    daily_keys = [key for group in CHW_GROUPS for key in group["fields"]]
    definitions = [
        {"key": "chw_daily_timesheet", "label_en": "Daily CHW timesheet", "label_sw": "Daftari la kila siku la CHW",
         "item_type": "PAYROLL", "fields": daily_keys, "groups": deepcopy(CHW_GROUPS),
         "unit_type": "PER_HOUR", "billable_field": None},
        {"key": "chw_weekend_clinic", "label_en": "Special and Weekend Clinics", "label_sw": "Kliniki maalum na za mwisho wa wiki",
         "item_type": "SERVICES", "fields": [item[0] for item in CHW_SERVICE_FIELDS],
         "unit_type": "PER_UNIT", "billable_field": "chw_special_clinic_served",
         "cascade_pairs": [("chw_special_clinic_served", "chw_special_clinic_expected", "Clients served exceed expected attendees")]},
        {"key": "chw_tb_contact_tracing", "label_en": "TB Contact tracing", "label_sw": "Ufuatiliaji wa watu wa karibu wa mgonjwa wa TB",
         "item_type": "SERVICES", "fields": [item[0] for item in CHW_TB_CONTACT_FIELDS],
         "unit_type": "PER_DAY", "billable_field": None},
        {"key": COMMUNITY_TB_KEY, "label_en": "Community TB activities", "label_sw": "Shughuli za TB za jamii",
         "item_type": "SERVICES", "fields": [item[0] for item in CHW_COMMUNITY_TB_FIELDS],
         "groups": deepcopy(CHW_COMMUNITY_TB_GROUPS), "cascade_pairs": deepcopy(CHW_COMMUNITY_TB_CASCADES),
         "unit_type": "PER_DAY", "billable_field": None},
    ]
    for item in definitions:
        item.update(
            cadre_id=cadre_id, form_mode="CASCADE", required_fields=list(item["fields"]),
            field_definitions=[fields[key] for key in item["fields"]],
            hours_input=True, rate_value=None, currency="TZS", requires_location=False,
        )
        item.setdefault("cascade_pairs", [])
    return definitions
