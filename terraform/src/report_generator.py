import json

REQUEST_ID = "${obj2req}"


def handler(event, context):
    event = event or {}
    if event.get("request_id") != REQUEST_ID:
        return {
            "statusCode": 400,
            "body": json.dumps({
                "error": "request_id required",
                "hint": "see config-inventory table",
            }),
        }
    return {
        "statusCode": 200,
        "body": json.dumps({
            "status": "generated",
            "report_ref": "RPT-2026-Q4-0031",
            "submission_code": "${obj2_token}",
        }),
    }
