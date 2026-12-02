"""Clearly labelled synthetic fixtures simulating TMview JSON payloads for offline tests."""

from __future__ import annotations

from typing import Any

SYNTHETIC_TMVIEW_SUCCESS_PAYLOAD: dict[str, Any] = {
    "totalResults": 2,
    "tradeMarks": [
        {
            "ST13": "SYNTH000000000001",
            "tmName": "SYNTHMARK ALPHA",
            "tmOffice": "EM",
            "applicationNumber": "018000001",
            "tradeMarkStatus": "Registered",
            "niceClass": [25, 35],
            "applicantName": ["Example Footwear Ltd", "Example IP Holdings"],
            "applicationDate": "2024-01-15T00:00:00.000Z",
        },
        {
            "ST13": "SYNTH000000000002",
            "tmName": "SYNTHMARK ÉTOILE",
            "tmOffice": "FR",
            "applicationNumber": "2024-998877",
            "tradeMarkStatus": "Pending",
            "niceClass": ["9", 42],
            "applicantName": ["Société Générale Exemple", "株式会社テスト"],
            "applicationDate": "2024-06-01T12:00:00.000Z",
        },
    ],
}

SYNTHETIC_TMVIEW_EMPTY_PAYLOAD: dict[str, Any] = {
    "totalResults": 0,
    "tradeMarks": [],
}

SYNTHETIC_TMVIEW_MISSING_OPTIONAL_PAYLOAD: dict[str, Any] = {
    "totalResults": 1,
    "tradeMarks": [
        {
            "ST13": None,
            "tmName": "PARTIAL RECORD",
            "tmOffice": "US",
            "applicationNumber": None,
            "tradeMarkStatus": None,
            "niceClass": None,
            "applicantName": None,
            "applicationDate": None,
        }
    ],
}
