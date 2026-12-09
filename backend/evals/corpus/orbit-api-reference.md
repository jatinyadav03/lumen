# Orbit Fleet API Reference

The Orbit Fleet API lets customers monitor and control Northwind delivery robots. This reference covers API version 3. The base URL is https://api.orbit.northwind.example/v3.

## Authentication

Every request needs an API key sent in the `X-Orbit-Key` header. Keys are created in the Orbit console under Settings > API keys. Each key belongs to one workspace and has either read-only or read-write scope.

Keys can be rotated without downtime: a rotated key stays valid for 72 hours after a new key is created, so clients can switch over gradually.

## Rate limits

Read-only keys can make 600 requests per minute. Read-write keys can make 120 requests per minute. Limits are counted per key, not per IP address.

When a limit is exceeded the API returns HTTP 429 with the error code ORB-4290 and a `Retry-After` header giving the number of seconds to wait. Clients should retry with exponential backoff.

## Robots

`GET /robots` lists robots in the workspace. Results are paginated with cursors: pass the `next_cursor` value from one response as the `cursor` parameter of the next request. The maximum page size is 200 robots; the default is 50.

`GET /robots/{id}` returns one robot, including battery level, last known position and status. The status is one of `idle`, `en_route`, `charging`, `maintenance` or `offline`. A robot is reported as `offline` when it has not sent a heartbeat for 90 seconds.

`POST /robots/{id}/commands` sends a command. Supported commands are `return_to_base`, `pause`, `resume` and `open_compartment`. The `open_compartment` command requires a one-time PIN in the request body and fails with ORB-4031 if the PIN is wrong.

## Webhooks

Webhooks notify your server about events such as `delivery.completed`, `robot.battery_low` and `robot.offline`. Each webhook request is signed with HMAC-SHA256 using your webhook secret, and the signature is sent in the `X-Orbit-Signature` header. Reject requests whose signature does not match.

Failed webhook deliveries are retried 8 times over 24 hours with exponential backoff. After the last failed attempt the webhook endpoint is disabled and the workspace owner receives an email.

## Error codes

| Code | HTTP status | Meaning |
|---|---|---|
| ORB-4001 | 400 | The request body is not valid JSON |
| ORB-4010 | 401 | The API key is missing or invalid |
| ORB-4031 | 403 | Wrong PIN for open_compartment |
| ORB-4040 | 404 | Robot or delivery not found |
| ORB-4090 | 409 | The robot is in maintenance and cannot accept commands |
| ORB-4290 | 429 | Rate limit exceeded |
| ORB-5030 | 503 | Fleet controller temporarily unavailable |

## Versioning and deprecation

Breaking changes are only introduced in a new major version. A major version is supported for at least 18 months after its successor is released. Version 2 of the API will be switched off on 30 June 2026.
