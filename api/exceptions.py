
from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    """
    Standard JSON format for DRF errors.
    """

    response = exception_handler(exc, context)

    if response is None:
        return None

    details = response.data

    if isinstance(details, dict) and "detail" in details:
        message = str(details["detail"])
    else:
        message = "Request validation failed."

    response.data = {
        "success": False,
        "error": {
            "code": response.status_code,
            "message": message,
            "details": details,
        },
    }

    return response
