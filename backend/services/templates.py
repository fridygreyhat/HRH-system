"""SMS event catalogue. Default texts are seeded as version 1; authorized users publish new versions.

Kiswahili defaults should be reviewed by a native speaker before production use.
SMS never carries patient data, GPS, bank/wallet details or payment amounts.
"""

EVENTS: dict[str, dict] = {
    "WORKLOG_SUBMITTED": {
        "recipient": "CTC In-Charge / Supervisor",
        "variables": ["provider", "period"],
        "en": "HRH: {provider} submitted a work log for {period}. Please review it in the HRH system.",
        "sw": "HRH: {provider} amewasilisha kumbukumbu ya kazi ya {period}. Tafadhali ihakiki kwenye mfumo wa HRH.",
    },
    "WORKLOG_OTP": {
        "recipient": "Provider",
        "variables": ["period", "code", "minutes"],
        "protected": True,  # transactional OTP: not editable, body never stored or logged
        "en": "HRH: Your confirmation code for the {period} work log is {code}. It expires in {minutes} minutes. Do not share it.",
        "sw": "HRH: Namba yako ya uthibitisho kwa kumbukumbu ya kazi ya {period} ni {code}. Itaisha baada ya dakika {minutes}. Usimpe mtu yeyote.",
    },
    "WORKLOG_CONFIRMED": {
        "recipient": "Cluster / Regional Technical Officer",
        "variables": ["provider", "period"],
        "en": "HRH: The {period} work log for {provider} was verified and confirmed by the provider. It awaits your technical review.",
        "sw": "HRH: Kumbukumbu ya kazi ya {provider} ya {period} imehakikiwa na kuthibitishwa. Inasubiri mapitio yako ya kitaalamu.",
    },
    "WORKLOG_ENDORSED": {
        "recipient": "RPM",
        "variables": ["provider", "period"],
        "en": "HRH: The {period} work log for {provider} passed technical review and awaits your authorization.",
        "sw": "HRH: Kumbukumbu ya kazi ya {provider} ya {period} imepita mapitio ya kitaalamu na inasubiri idhini yako.",
    },
    "WORKLOG_APPROVED": {
        "recipient": "Provider",
        "variables": ["period"],
        "en": "HRH: Your work log for {period} has been approved. This is not a payment confirmation.",
        "sw": "HRH: Kumbukumbu yako ya kazi ya {period} imeidhinishwa. Huu si uthibitisho wa malipo.",
    },
    "WORKLOG_RETURNED": {
        "recipient": "Provider",
        "variables": ["period", "comment"],
        "en": "HRH: Your work log for {period} was returned for correction: {comment}",
        "sw": "HRH: Kumbukumbu yako ya kazi ya {period} imerudishwa kwa marekebisho: {comment}",
    },
    "WORKLOG_REOPENED": {
        "recipient": "Provider",
        "variables": ["period", "comment"],
        "en": "HRH: Your approved work log for {period} was reopened for correction: {comment}",
        "sw": "HRH: Kumbukumbu yako ya kazi ya {period} iliyoidhinishwa imefunguliwa tena kwa marekebisho: {comment}",
    },
    "WORKLOG_REJECTED": {
        "recipient": "Provider",
        "variables": ["period", "comment"],
        "en": "HRH: Your work log for {period} was rejected: {comment}",
        "sw": "HRH: Kumbukumbu yako ya kazi ya {period} imekataliwa: {comment}",
    },
    "WORKLOG_RETURNED_TO_REVIEWER": {
        "recipient": "Previous-stage reviewer",
        "variables": ["provider", "period", "comment"],
        "en": "HRH: The {period} work log for {provider} was returned to you for re-review: {comment}",
        "sw": "HRH: Kumbukumbu ya kazi ya {provider} ya {period} imerudishwa kwako kwa mapitio upya: {comment}",
    },
    "PAYMENT_DETAILS_CODE": {
        "recipient": "Provider, on their registered phone",
        "variables": ["code", "minutes"],
        "protected": True,  # transactional code: not editable, body never stored or logged
        "en": "HRH: Code {code} confirms a change to your payment details. It expires in {minutes} minutes. Do not share it. If you did not ask for this, tell your supervisor now.",
        "sw": "HRH: Namba {code} inathibitisha kubadilisha taarifa zako za malipo. Itaisha baada ya dakika {minutes}. Usimpe mtu yeyote. Kama hukuomba, mjulishe msimamizi wako sasa.",
    },
    "PAYMENT_DETAILS_CHANGED": {
        "recipient": "Provider, on their registered phone",
        "variables": [],
        "en": "HRH: Your payment details were changed. If this was not you, contact your administrator now.",
        "sw": "HRH: Taarifa zako za malipo zimebadilishwa. Kama si wewe, wasiliana na msimamizi wako sasa.",
    },
    "WORKLOG_REMINDER": {
        "recipient": "Currently assigned reviewer",
        "variables": ["provider", "period", "hours"],
        "en": "HRH: The {period} work log for {provider} has waited for your action for more than {hours} hours.",
        "sw": "HRH: Kumbukumbu ya kazi ya {provider} ya {period} imesubiri hatua yako kwa zaidi ya saa {hours}.",
    },
    "WORKLOG_FINANCE_REVIEW": {
        "recipient": "Regional Finance",
        "variables": ["provider", "period"],
        "en": "HRH: RM authorized {provider}'s {period} log. Review the validated amount and route it to the correct payment channel.",
        "sw": "HRH: RM ameidhinisha kumbukumbu ya {provider} ya {period}. Kagua kiasi na elekeza kwenye njia sahihi ya malipo.",
    },
    "WORKLOG_FINANCE_HOLD": {
        "recipient": "Regional Program Manager",
        "variables": ["provider", "period"],
        "en": "HRH: Finance routing for {provider}, {period}, is on budget hold. Review the budget before payment.",
        "sw": "HRH: Malipo ya {provider}, {period}, yamesimamishwa kwa sababu ya bajeti. Kagua bajeti kabla ya malipo.",
    },
    "CLAIM_BUDGET_HOLD": {
        "recipient": "Regional Program Manager",
        "variables": ["provider", "period", "claim_id"],
        "en": "HRH: Claim #{claim_id} for {provider}, {period}, is on budget hold. Review the claim and its budget line.",
        "sw": "HRH: Dai #{claim_id} la {provider}, {period}, limesimamishwa kwa sababu ya bajeti. Kagua dai na mstari wake wa bajeti.",
    },
    "PAYMENT_RECORDED": {
        "recipient": "Provider",
        "variables": ["period", "reference"],
        "en": "HRH: A payment for your {period} claim has been recorded as paid. Reference: {reference}.",
        "sw": "HRH: Malipo ya dai lako la {period} yamerekodiwa kuwa yamelipwa. Kumbukumbu: {reference}.",
    },
    "SALARY_PAYMENT_RECORDED": {
        "recipient": "Provider on Payroll (HCP, Data Clerk, CHW)",
        "variables": ["month", "reference"],
        "en": "HRH: Your CSO has recorded a payment of your {month} pay. Reference: {reference}.",
        "sw": "HRH: CSO yako imerekodi malipo ya mshahara/posho yako ya {month}. Kumbukumbu: {reference}.",
    },
    "REVIEW_DIGEST": {
        "recipient": "Reviewer (CTC In-Charge, Technical, RM, Regional Finance)",
        "variables": ["count", "total"],
        "en": "HRH: You have {count} new timesheets to review ({total} waiting in total). Please review them in the HRH system.",
        "sw": "HRH: Una majedwali mapya {count} ya kukagua (jumla {total} yanasubiri). Tafadhali yakague kwenye mfumo wa HRH.",
    },
    "REVIEW_OVERDUE": {
        "recipient": "Reviewer (CTC In-Charge, Technical, RM, Regional Finance)",
        "variables": ["count", "hours"],
        "en": "HRH: Reminder: {count} timesheets have waited for your review for more than {hours} hours. Please review them in the HRH system.",
        "sw": "HRH: Ukumbusho: majedwali {count} yamesubiri ukaguzi wako kwa zaidi ya saa {hours}. Tafadhali yakague kwenye mfumo wa HRH.",
    },
    "TIMESHEET_DUE": {
        "recipient": "Provider who has not submitted",
        "variables": ["period", "deadline"],
        "en": "HRH: Reminder: submit your {period} timesheet by {deadline}. Open the HRH system to complete and submit it.",
        "sw": "HRH: Ukumbusho: wasilisha jedwali lako la {period} kabla ya {deadline}. Fungua mfumo wa HRH kulikamilisha na kuliwasilisha.",
    },
    "PHONE_CHANGED": {
        "recipient": "The previous number of a staff member whose phone was changed",
        "variables": ["name"],
        "en": "HRH: The phone number on {name}'s HRH Pay record was changed from this number. If you did not ask for this, tell your supervisor or the HRH office now.",
        "sw": "HRH: Namba ya simu kwenye taarifa za HRH Pay za {name} imebadilishwa kutoka namba hii. Kama hukuomba hivi, mjulishe msimamizi wako au ofisi ya HRH sasa.",
    },
    "PASSWORD_RESET": {
        "recipient": "A user whose password an administrator reset",
        "variables": ["name"],
        "en": "HRH: {name}, an administrator reset your HRH Pay password. If you did not ask for this, tell the HRH office now.",
        "sw": "HRH: {name}, msimamizi wa mfumo amebadilisha nenosiri lako la HRH Pay. Kama hukuomba hivi, ijulishe ofisi ya HRH sasa.",
    },
    "WELCOME": {
        "recipient": "Newly registered provider or reviewer",
        "variables": ["name"],
        "en": "HRH: Welcome {name}. This number is registered for HRH Pay messages: timesheet reminders, reviews and approvals.",
        "sw": "HRH: Karibu {name}. Namba hii imesajiliwa kupokea ujumbe wa HRH Pay: ukumbusho wa majedwali, ukaguzi na idhini.",
    },
}
LANGUAGES = ("en", "sw")
PROTECTED_EVENTS = {name for name, e in EVENTS.items() if e.get("protected")}
