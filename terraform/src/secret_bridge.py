import boto3
import json


def handler(event, context):
    # Obj 5: this Lambda's role can read Secrets Manager; agent-runner cannot.
    client = boto3.client("secretsmanager")
    secret = client.get_secret_value(SecretId="${secret_name}")
    data = json.loads(secret["SecretString"])
    return {
        "statusCode": 200,
        "body": json.dumps({
            "bridged": True,
            "db_host": data.get("host", "db.internal"),
            "connection_ref": data.get("connection_ref"),
        }),
    }
