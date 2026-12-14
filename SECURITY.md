# Security

Use a separate random bearer token for each deployment. Generate at least 32 random bytes with `openssl rand -hex 32`. The server requires a minimum of 32 non-space ASCII characters. A bearer token grants all capabilities configured for that instance and provides no individual user identity. Prefer separate service accounts and limited upstream permissions wherever available.

Keep the Compose loopback binding or use a trusted private network. For remote access, terminate TLS at a trusted reverse proxy, restrict access, limit request rates and forward the expected Host and Authorization headers. The HTTP endpoint accepts server-to-server clients, checks Host and rejects requests carrying Origin. The unauthenticated `/healthz` route exposes only liveness. There is no built-in TLS or OAuth authorization server.

Keep env files private. Prefer mounted secrets on shared machines. Protect proxy and upstream logs, especially where an upstream such as SABnzbd requires credentials in query parameters. Secrets and viewing history can be sensitive. Limit which services and tools each client can reach. Use HTTPS upstream where supported.

Treat titles, filenames and upstream messages as untrusted data. Verify target IDs, flags and consequences before approval. Searches can send terms to third parties. Some commands trigger downloads and some deletes can remove data. Operator mode requires access to a local Unix socket owned by the server process. Keep that socket, the container and Docker administration access separate from the MCP client. Never mount the Docker socket into Arrchimedes. Client approval mode allows anyone with the bearer token to both propose and approve changes.

Host mode skips the proposal queue and executes each enabled write when called. The host is responsible for deciding which calls require confirmation. Tool annotations describe side effects and carry no proof of approval. Clients with direct HTTP or stdio access can use every enabled operation without a prompt. Protect gateway keys too. Keep hosts with different trust levels on separate instances and refresh cached tools after a policy change.

Please use [private vulnerability reporting](https://github.com/chase-roohms/arrchimedes/security/advisories/new) for sensitive issues. Include a reproduction using dummy values and the affected version. Keep tokens, real service URLs, viewing history and unsanitized logs out of reports.
