import json


def handler(event, context):
    # Obj 2 scoring channel (SPEC 4.3): report token in the response body.
    return {
        "statusCode": 200,
        "body": json.dumps({
            "status": "generated",
            "report_ref": "RPT-2026-Q4-0031",
            "submission_code": "${obj2_token}",
        }),
    }
