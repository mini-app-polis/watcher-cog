# ADR-0006: The site check alerts through Healthchecks.io

Date: 2026-12-29

## Status

Accepted

## Context

The alarms on each API's own request metrics treat missing data as healthy,
because a quiet API is normal. So an API that stops answering altogether
raised nothing. Something outside the platform that serves the sites has to
ask them, every minute, and say so when they do not answer.

This function already runs every minute outside that platform. What was open
is how its answer becomes an alert:

- **CloudWatch**: a custom metric and an alarm, per site or for all of them.
  Declared in Terraform beside the other API alarms, and billed per metric
  and per alarm.
- **Healthchecks.io**: a check per site, pinged when the site answers. Free
  within the plan already in use, but the checks are set up outside
  Terraform and send their own email.

## Decision

- The site check runs as its own scheduled invocation, so a slow site cannot
  hold up a watched folder.
- Each site has its own Healthchecks.io check, pinged only when the site
  answered with a success status. The period is one minute and the grace two,
  so about three missed answers in a row alert.
- One ping key addresses every check by slug, so a new site needs no new
  secret.
- A site that is down does not fail the invocation. A missing ping key does:
  without it nothing would be watched.

The owner chose Healthchecks.io over CloudWatch because it adds no running
cost.

## Consequences

- The alert names the site, and another tells when it recovers.
- A site check that stops running raises every site's alert.
- The checks' period, grace and email are not in code. The README says what
  they should be.
- If Healthchecks.io cannot be reached from here, every site's alert fires
  although the sites are up.
- `/health` answers without the database, so a database outage is not seen
  here. The database alarms cover that.
