# Stalwart setup troubleshooting

## 0.16 admin UI says sign-in is not configured

Stalwart 0.16 uses the WebUI 1.x sign-in flow. If a 2.x WebUI bundle has been cached on a 0.16 server, `/admin` may show:

> Sign-in is not configured: the identity provider does not support client metadata documents and no OAuth client id is configured for this application.

This is an admin-interface version mismatch; it does not by itself mean that mailbox data is lost. Stalwart support recommends pinning the `Application` resource to WebUI `v1.0.11` and refreshing the application bundle on 0.16.27. See the [Stalwart support guidance](https://support.stalw.art/t/sign-in-is-not-configured-the-identity-provider-does-not-support-client-metadata-documents-and-no-oauth-client-id-is-configured-for-this-application/2328).

Use this only after the initial Stalwart setup has completed and the server has a persistent configuration. It is not a bootstrap procedure. Back up Stalwart configuration and data first. Run the matching Stalwart CLI container on the same Docker network namespace as the Stalwart service; substitute the actual container name and the application ID returned by the query.

```sh
read -rsp 'Stalwart administrator password: ' STALWART_PASSWORD
printf '\n'
export STALWART_URL='http://127.0.0.1:8080'
export STALWART_USER='admin@example.com'
export STALWART_PASSWORD

docker run --rm --network container:stalwart \
  -e STALWART_URL -e STALWART_USER -e STALWART_PASSWORD \
  stalwartlabs/cli query Application --fields id
```

For a normal installation without the recovery listener, set `STALWART_URL` to the server's trusted HTTPS JMAP base URL instead, such as `https://mail.example.com`.

After identifying the application ID, update its bundle and refresh it:

```sh
docker run --rm --network container:stalwart \
  -e STALWART_URL -e STALWART_USER -e STALWART_PASSWORD \
  stalwartlabs/cli update Application APPLICATION_ID \
  --json '{"resourceUrl":"https://github.com/stalwartlabs/webui/releases/download/v1.0.11/webui.zip"}'

docker run --rm --network container:stalwart \
  -e STALWART_URL -e STALWART_USER -e STALWART_PASSWORD \
  stalwartlabs/cli create Action/UpdateApps

unset STALWART_PASSWORD
```

Replace `stalwart` with the Compose container name if needed. Do not expose the bootstrap listener publicly. After the login is restored, continue to the Postlane mail-server connection step and create a restricted management credential; do not store the Stalwart administrator password in Postlane.

For a fresh installation still in bootstrap mode, follow the bootstrap instructions in [deployment.md](deployment.md); this UI bundle recovery path does not apply until initial setup has completed.
