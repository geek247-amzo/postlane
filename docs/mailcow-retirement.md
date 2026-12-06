# Mailcow retirement and Stalwart cutover

Postlane's self-hosted Compose profile uses Stalwart as its only integrated mail server. A normal installation does not require a Mailcow service. Removing the Mailcow runtime integration from Postlane does not, by itself, migrate Mailcow's mailboxes or make an existing Mailcow deployment safe to shut down.

## What this release provides

- The Compose stack runs Postlane, its worker, PostgreSQL, Caddy, and Stalwart.
- Postlane can create hosted Stalwart domains and accounts, manage quotas and receiving aliases, inspect DKIM records, and operate selected mail queue and relay settings when given a restricted Stalwart management credential.
- The Postlane worker syncs messages from hosted mailboxes over IMAP; submission uses SMTP. Postlane stores workspace metadata and a bounded recent-message cache, not the sole copy of each mailbox's full history.
- Mailcow is not needed by the Postlane code path after the new installation has been migrated and verified.

## What still needs an operator-run migration

The public installer currently starts Stalwart in bootstrap mode, but still requires separate Stalwart setup and manual creation of a restricted management key. Postlane can validate and store that key from **Settings → Mail server**, so no `.env` edit or container recreation is needed. Mail DNS and mail TLS still require operator configuration. It does not yet provide one Postlane wizard that completes every Stalwart bootstrap, DNS, TLS, and account setup step.

There is no Mailcow-to-Stalwart data migration command in this repository. Before cutover, an operator must separately migrate mailbox messages and folders, reconcile accounts and aliases, and run a final delta sync. Keep source mailbox data available until the new server passes the acceptance checks. Do not infer data migration success from Postlane's recent-message cache.

## Cutover gates

1. Record the source Mailcow version, domains, mailboxes, aliases, quotas, catch-alls, routing rules, TLS state, and queue state in a protected private deployment record.
2. Make and restore-test protected backups of Mailcow, the Postlane database, Stalwart, and the encryption keys. Verify enough disk space for a second mail-store copy.
3. Deploy the public Postlane revision to an isolated host. Test hosted account provisioning, IMAP sync, SMTP submission, aliases, quotas, DKIM, TLS, unauthenticated-relay rejection, and external inbound and outbound delivery using synthetic accounts and approved test recipients.
4. Migrate mailbox data and settings. Compare mailbox counts, folder counts, message counts, aliases, quotas, and sampled message content. Verify users can authenticate with the agreed credentials.
5. Resolve DNS, stable public IP, reverse DNS, SPF, DKIM, DMARC, and mail TLS. Test inbound and outbound mail through independent external providers. A successful container health check is not mail-flow evidence.
6. Run a final delta sync, change only the approved hosted-domain MX records, monitor delivery and queue status, and retain Mailcow unchanged as the rollback source through the agreed observation window.
7. Retire Mailcow only after Postlane and Stalwart pass every production acceptance gate and the owner confirms rollback is no longer required.

## Stalwart version handling

Compose pins Stalwart 0.16.27 for the migration-compatible rehearsal path. Stalwart documents 0.16.27 as the source version for migration to 1.x; 1.x cannot open a 0.16 data store in place. Moving to 1.x requires a separate new-store migration and verification. Never change the image tag on a populated volume as a routine upgrade.

## Remaining product work

- Automate Stalwart bootstrap and least-privilege management-key creation without giving the web application unrestricted host or mail-server administrator access.
- Validate the management adapter against the selected Stalwart release and preserve a tested migration path for existing stores.
- Add an operator-guided Mailcow import/delta-sync workflow or a supported external migration procedure with machine-checkable reconciliation.
- Finish live delivery, restore, backup, and rollback rehearsals for each production installation before changing MX or removing Mailcow.
