"""Native HAAPI requests shared by the desktop and drop-in HTTP origins."""

from urllib.parse import parse_qs, urlsplit

DEVICE_INFO_PATH = "/json/Ankama/v5/Account/SendDeviceInfos"


def validate_device_form(content_type, payload):
    """Validate the native form without retaining or logging device identifiers."""
    if content_type != "application/x-www-form-urlencoded":
        raise ValueError("Expected a device information form")
    try:
        fields = parse_qs(
            payload.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=16,
        )
    except ValueError:
        raise ValueError("Invalid device information form") from None
    if any(
        len(fields.get(field, ())) != 1 or not fields[field][0]
        for field in ("session_id", "connection_type", "client_type")
    ):
        raise ValueError("Missing or duplicate device information fields")


def dispatch(domain, method, path, api_key):
    request = urlsplit(path)
    if request.path == DEVICE_INFO_PATH:
        if method != "POST":
            raise ValueError("Expected a device information POST")
        domain.authenticate(api_key)
        return None
    if request.path == "/json/Ankama/v5/Account/CreateToken":
        parameters = parse_qs(request.query, keep_blank_values=True)
        if method != "GET" or parameters.get("game") != ["99"]:
            raise ValueError("Unsupported intergame token request")
        from wakfu_server.intergame_domain import Intergame

        return Intergame(domain.store).issue_token(api_key)
    if request.path == "/json/Ankama/v5/Shop/GetAccessTokenFromAnkamaApiKey":
        domain.authenticate(api_key)
        return {"token": api_key}
    if request.path == "/json/Ankama/v5/Money/OgrinsAmount":
        balance = domain.balance(api_key)
        amount = (
            balance.get("balance", balance.get("amount", 0))
            if isinstance(balance, dict)
            else balance
        )
        return {"amount": amount, "currency": "OGR"}
    if request.path == "/json/Ankama/v5/Cms/PollInGame/Get":
        parameters = parse_qs(request.query, keep_blank_values=True)
        if method != "GET" or any(
            len(parameters.get(field, ())) != 1 or not parameters[field][0]
            for field in ("site", "lang", "page", "count")
        ):
            raise ValueError("Invalid poll request")
        if int(parameters["page"][0]) < 0 or int(parameters["count"][0]) < 0:
            raise ValueError("Invalid poll pagination")
        domain.authenticate(api_key)
        # The native response is a list. Wakemu publishes no in-game CMS polls.
        return []
    raise LookupError("Unknown HAAPI endpoint")
