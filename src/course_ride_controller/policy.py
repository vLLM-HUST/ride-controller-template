"""Put your request policy here."""


def prepare_request(request: dict) -> dict:
    """Return the request to send to the model service."""
    # Add the proposed behavior and write tests for its trigger and fallback.
    return dict(request)


def decide(candidates, cursor):
    """Pick from configured endpoints. No implicit health check or retry."""
    if not candidates:
        return None
    return candidates[cursor % len(candidates)]
