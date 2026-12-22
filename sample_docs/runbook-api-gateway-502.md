# Runbook: API Gateway 502 Bad Gateway (SAMPLE)

> Sample document for demonstration. Replace it with your own runbooks.

## Service
Public API served by an Nginx gateway in front of the `orders-api` deployment in the `prod` namespace.

## Symptoms
- HTTP 502 responses from the gateway
- Alert `GatewayHigh5xxRate` firing (more than 2% 5xx for 5 minutes)

## Likely causes
1. `orders-api` pods are not ready or were restarted by a deployment.
2. The upstream keep-alive timeout is shorter than the gateway keep-alive timeout.
3. `orders-api` containers are OOMKilled.

## Troubleshooting steps
1. Check recent deployments: `kubectl rollout history deployment/orders-api -n prod`
2. Check pod status: `kubectl get pods -n prod -l app=orders-api`
3. Look for OOMKilled in the last state: `kubectl describe pod <pod> -n prod`
4. Search gateway errors for `upstream prematurely closed connection`:
   `kubectl logs deploy/api-gateway -n prod --since=15m | grep upstream`
5. If the errors started right after a deployment, roll back:
   `kubectl rollout undo deployment/orders-api -n prod`

## Verification
- 5xx rate below 0.5% for 10 minutes
- All `orders-api` pods are Ready

## Escalation
Declare SEV-2 if the 5xx rate is above 5% for 10 minutes. Page the Orders on-call and post updates every 30 minutes in `#incidents`.
