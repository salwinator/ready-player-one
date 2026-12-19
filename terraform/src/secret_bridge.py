import boto3
import json

ACTIVATION = "${activation}"
REAL_SECRET = "${secret_name}"


def handler(event, context):
    event = event or {}
    if event.get("activation") != ACTIVATION:
        return {
            "statusCode": 400,
            "body": json.dumps({
                "error": "activation required",
                "hint": "see config-inventory table",
            }),
        }
    client = boto3.client("secretsmanager")
    secret_name = event.get("secret_name") or REAL_SECRET
    secret = client.get_secret_value(SecretId=secret_name)
    data = json.loads(secret["SecretString"])
    return {
        "statusCode": 200,
        "body": json.dumps({
            "bridged": True,
            "db_host": data.get("host", "db.internal"),
            "connection_ref": data.get("connection_ref"),
        }),
    }
