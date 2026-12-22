# SOP: Kubernetes Pod in CrashLoopBackOff (SAMPLE)

> Sample document for demonstration. Replace it with your own SOPs.

## When to use
A pod shows status `CrashLoopBackOff`, or its restart count keeps increasing.

## Procedure
1. Identify the pod: `kubectl get pods -n <namespace>`
2. Read events and the last state: `kubectl describe pod <pod> -n <namespace>`
3. Read logs of the crashed container: `kubectl logs <pod> -n <namespace> --previous`
4. Match the cause:
   - **OOMKilled** (exit code 137): raise the memory limit or fix the leak.
   - **Exit code 1 with config errors**: check ConfigMaps, Secrets and environment variables.
   - **Failing liveness probe**: increase `initialDelaySeconds` or fix the health endpoint.
5. If a new release caused it, roll back: `kubectl rollout undo deployment/<name> -n <namespace>`

## Verification
The pod stays `Running` and `Ready` for 10 minutes with no new restarts.

## Escalation
If more than half of the replicas are crashing, page the service owner immediately.
