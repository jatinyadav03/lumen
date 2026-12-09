# Postmortem: Delivery dispatch outage, 14 March 2026

Status: final. Author: Fleet Reliability team. Severity: SEV-1.

## Summary

On 14 March 2026 between 11:42 and 13:19 CET, new deliveries could not be dispatched in the Leipzig and Dresden service areas. Robots already en route completed their deliveries normally. The outage lasted 97 minutes.

## Impact

1,846 delivery requests failed during the incident, and 312 customers contacted support. Partners were issued service credits totalling 41,500 euros under the availability agreement. No robots were damaged and no customer data was exposed.

## Timeline

- 11:30 A configuration change to the route planner's map tile cache was deployed to production.
- 11:42 Dispatch error rates rose above 50 percent. The on-call engineer was paged automatically.
- 12:05 The incident was declared SEV-1 and an incident commander was assigned.
- 12:40 The team identified that the route planner was failing to load map tiles for the Saxony region.
- 13:02 The configuration change was rolled back.
- 13:19 Dispatch recovered fully after cache warm-up.

## Root cause

The configuration change reduced the map tile cache's time-to-live from 24 hours to 24 seconds because the value was entered in seconds while the field expected hours. With tiles expiring almost immediately, the route planner sent about 40 times its normal request volume to the map tile service, which hit its connection limit and started rejecting requests. The route planner treated missing tiles as a fatal error instead of falling back to cached tiles.

## What went well

Automatic paging worked and the on-call engineer acknowledged within 3 minutes. Robots already on the road were unaffected because they carry their own copy of the route.

## What went wrong

The configuration change was not covered by the canary process, which only applies to code deployments. It took 58 minutes from the first alert to identifying the cause because the map tile service's dashboards were not linked from the dispatch runbook.

## Action items

1. Add units to every duration field in the configuration schema (owner: Platform team, due 15 April 2026).
2. Route configuration changes through the same canary process as code (owner: Release Engineering, due 30 April 2026).
3. Make the route planner fall back to stale tiles when the tile service fails (owner: Routing team, due 31 May 2026).
4. Link map tile dashboards from the dispatch runbook (owner: Fleet Reliability, due 21 March 2026, done).
