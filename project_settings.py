"""Validation for the project settings an admin can set or change."""
import os
from datetime import datetime, timedelta, timezone

from database import db

_TEXT_FIELDS = ("projectName", "projectDescription", "projectInstruction", "projectGuardrails")


def parse_phone(value):
    digits = "".join(c for c in str(value) if c.isdigit())
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:  # an Indian number typed without its country code
        digits = "91" + digits
    if not 11 <= len(digits) <= 15:
        raise ValueError("phone must include the country code, for example 919876543210")
    return digits


def parse_settings(data, project_id=None):
    """
    Turns a request body into fields to store. Unknown keys are ignored and
    null clears a limit. Raises ValueError with a readable message.
    """
    out = {}
    for field in _TEXT_FIELDS:
        if field in data:
            if not isinstance(data[field], str):
                raise ValueError(f"{field} must be text")
            out[field] = data[field]

    if "projectStatus" in data:
        if data["projectStatus"] not in ("active", "inactive"):
            raise ValueError("projectStatus must be active or inactive")
        out["projectStatus"] = data["projectStatus"]

    if "aiMode" in data:
        if data["aiMode"] not in ("free", "standard"):
            raise ValueError("aiMode must be free or standard")
        if data["aiMode"] == "free" and not os.getenv("GROQ_API_KEY"):
            raise ValueError("The free AI needs GROQ_API_KEY on the server")
        out["aiMode"] = data["aiMode"]

    if "trialDays" in data:
        days = data["trialDays"]
        if days is None:
            out["trialEndsAt"] = None
        elif isinstance(days, bool) or not isinstance(days, (int, float)) or not 0 < days <= 365:
            raise ValueError("trialDays must be between 0 and 365, or null for no trial")
        else:
            out["trialEndsAt"] = datetime.now(timezone.utc) + timedelta(days=days)

    if "replyLimit" in data:
        limit = data["replyLimit"]
        if limit is not None and (isinstance(limit, bool) or not isinstance(limit, int) or limit < 0):
            raise ValueError("replyLimit must be a whole number, or null for no limit")
        out["replyLimit"] = limit

    if "staffAlert" in data:
        alert = data["staffAlert"]
        if alert is None:
            out["staffAlert"] = None
        elif not isinstance(alert, dict) or not alert.get("phone"):
            raise ValueError("staffAlert needs a phone")
        else:
            out["staffAlert"] = {
                "phone": parse_phone(alert["phone"]),
                "templateName": alert.get("templateName"),
                "templateLanguage": alert.get("templateLanguage", "en"),
            }

    if "whatsapp" in data:
        wa = data["whatsapp"]
        if wa is None:
            out["whatsapp"] = None
        elif not isinstance(wa, dict) or not wa.get("phoneNumberId"):
            raise ValueError("whatsapp needs a phoneNumberId")
        else:
            number_id = str(wa["phoneNumberId"])
            # Two projects on one number would answer from the wrong documents.
            if db["adminprojects"].find_one(
                {"whatsapp.phoneNumberId": number_id, "projectId": {"$ne": project_id}}
            ):
                raise ValueError("That WhatsApp number is already connected to another project")
            out["whatsapp"] = {"phoneNumberId": number_id}
            if wa.get("accessToken"):
                from phase4_integrations.crypto import encrypt_credential
                out["whatsapp"]["accessTokenEncrypted"] = encrypt_credential(str(wa["accessToken"]))
            else:
                # Saving the same number without retyping its token keeps the token.
                current = db["adminprojects"].find_one({"projectId": project_id}) or {}
                current = current.get("whatsapp") or {}
                if current.get("phoneNumberId") == number_id and "accessTokenEncrypted" in current:
                    out["whatsapp"]["accessTokenEncrypted"] = current["accessTokenEncrypted"]
    return out


def public_view(project):
    """A project as returned by the API: no database id and no stored token."""
    view = {k: v for k, v in project.items() if k not in ("_id", "embedding")}
    if view.get("whatsapp"):
        view["whatsapp"] = {
            "phoneNumberId": view["whatsapp"].get("phoneNumberId"),
            "hasOwnAccessToken": "accessTokenEncrypted" in view["whatsapp"],
        }
    return view
