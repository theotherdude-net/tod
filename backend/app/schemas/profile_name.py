"""Shared name constraints for credential and SNMP profile writes."""


def validate_profile_name(value: str) -> str:
    value = value.strip()
    if not 1 <= len(value) <= 255:
        raise ValueError("Name must be 1-255 characters")
    return value
