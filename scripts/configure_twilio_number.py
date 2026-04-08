from __future__ import annotations

import argparse
import base64
import json
import urllib.parse
import urllib.request


def _request(*, method: str, url: str, account_sid: str, auth_token: str, data: dict[str, str] | None = None) -> dict:
    payload = None
    headers: dict[str, str] = {}
    if data is not None:
        payload = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"

    request = urllib.request.Request(url, data=payload, method=method, headers=headers)
    auth = base64.b64encode(f"{account_sid}:{auth_token}".encode()).decode()
    request.add_header("Authorization", f"Basic {auth}")
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def _find_number(*, account_sid: str, auth_token: str, phone_number: str) -> dict:
    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/IncomingPhoneNumbers.json?PageSize=50"
    payload = _request(method="GET", url=url, account_sid=account_sid, auth_token=auth_token)
    for item in payload.get("incoming_phone_numbers", []):
        if item.get("phone_number") == phone_number:
            return item
    raise SystemExit(f"Phone number not found: {phone_number}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Update a Twilio phone number Voice webhook.")
    parser.add_argument("--account-sid", required=True)
    parser.add_argument("--auth-token", required=True)
    parser.add_argument("--phone-number", required=True)
    parser.add_argument("--voice-url", required=True)
    parser.add_argument("--voice-method", default="POST")
    args = parser.parse_args()

    item = _find_number(
        account_sid=args.account_sid,
        auth_token=args.auth_token,
        phone_number=args.phone_number,
    )
    sid = item["sid"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{args.account_sid}/IncomingPhoneNumbers/{sid}.json"
    updated = _request(
        method="POST",
        url=url,
        account_sid=args.account_sid,
        auth_token=args.auth_token,
        data={
            "VoiceUrl": args.voice_url,
            "VoiceMethod": args.voice_method,
        },
    )
    print(
        json.dumps(
            {
                "sid": updated.get("sid"),
                "phone_number": updated.get("phone_number"),
                "voice_url": updated.get("voice_url"),
                "voice_method": updated.get("voice_method"),
            },
            ensure_ascii=True,
        )
    )


if __name__ == "__main__":
    main()
