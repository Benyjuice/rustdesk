#!/usr/bin/env python3
"""
Apply IP4P (2001:0000:0000:0000:0000:<port>:<ipv4_hi>:<ipv4_lo>) support patch
to RustDesk across all server types, supporting both bare hosts (ip4p.example.com)
and URI prefixes (ip4p://ip4p.example.com, ip4ps://api.example.com):
  - ID / Rendezvous server (TCP & UDP)
  - Relay server (TCP)
  - Direct IP / NAT test (TCP & UDP)
  - WebSocket server (ws:// / wss://)
  - API server (http:// / https:// / ip4p:// / ip4ps:// via reqwest)
"""

import os
import sys


def patch_file(path: str, replacements: list[tuple[str, str]]) -> None:
    if not os.path.exists(path):
        print(f"Error: file not found: {path}", file=sys.stderr)
        sys.exit(1)

    with open(path, "r", encoding="utf-8") as f:
        content = f.read()

    for idx, (old, new) in enumerate(replacements, start=1):
        if old not in content:
            print(f"Error: hunk #{idx} did not match in {path}", file=sys.stderr)
            sys.exit(1)
        content = content.replace(old, new, 1)

    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"Patched {path} successfully.")


def main() -> None:
    root = sys.argv[1] if len(sys.argv) > 1 else "."

    # 1. libs/hbb_common/src/socket_client.rs
    helpers_and_check_port = '''#[inline]
pub fn strip_ip4p_scheme(host: &str) -> &str {
    host.strip_prefix("ip4p://")
        .or_else(|| host.strip_prefix("IP4P://"))
        .unwrap_or(host)
}

#[inline]
pub fn decode_ip4p(addr: SocketAddr) -> SocketAddr {
    if let SocketAddr::V6(v6) = addr {
        let s = v6.ip().segments();
        // IP4P: 2001:0000:0000:0000:0000:<port>:<ipv4_hi>:<ipv4_lo>
        if s[0] == 0x2001 && s[1] == 0 && s[2] == 0 && s[3] == 0 && s[4] == 0 && s[5] != 0 {
            let port = s[5];
            let ipv4 = std::net::Ipv4Addr::new(
                (s[6] >> 8) as u8,
                (s[6] & 0xff) as u8,
                (s[7] >> 8) as u8,
                (s[7] & 0xff) as u8,
            );
            return SocketAddr::V4(std::net::SocketAddrV4::new(ipv4, port));
        }
    }
    addr
}

#[inline]
pub fn check_port<T: std::string::ToString>(host: T, port: i32) -> String {
    let host = host.to_string();
    let host = strip_ip4p_scheme(&host).to_string();'''

    patch_file(
        os.path.join(root, "libs/hbb_common/src/socket_client.rs"),
        [
            (
                '''#[inline]
pub fn check_port<T: std::string::ToString>(host: T, port: i32) -> String {
    let host = host.to_string();''',
                helpers_and_check_port,
            ),
            (
                '''#[inline]
pub fn increase_port<T: std::string::ToString>(host: T, offset: i32) -> String {
    let host = host.to_string();''',
                '''#[inline]
pub fn increase_port<T: std::string::ToString>(host: T, offset: i32) -> String {
    let host = host.to_string();
    let host = strip_ip4p_scheme(&host).to_string();''',
            ),
            (
                '''pub fn split_host_port<T: std::string::ToString>(host: T) -> Option<(String, i32)> {
    let host = host.to_string();''',
                '''pub fn split_host_port<T: std::string::ToString>(host: T) -> Option<(String, i32)> {
    let host = host.to_string();
    let host = strip_ip4p_scheme(&host).to_string();''',
            ),
            (
                '''    if is_ws_endpoint(&target_str) {
        return Ok(Stream::WebSocket(
            websocket::WsFramedStream::new(target_str, None, ms_timeout).await?,
        ));
    }
    connect_tcp_local(target, None, ms_timeout).await''',
                '''    if is_ws_endpoint(&target_str) {
        return Ok(Stream::WebSocket(
            websocket::WsFramedStream::new(target_str, None, ms_timeout).await?,
        ));
    }
    if let Some(stripped) = target_str
        .strip_prefix("ip4p://")
        .or_else(|| target_str.strip_prefix("IP4P://"))
    {
        return connect_tcp_local(
            check_port(stripped, crate::config::RENDEZVOUS_PORT),
            None,
            ms_timeout,
        )
        .await;
    }
    connect_tcp_local(target, None, ms_timeout).await''',
            ),
            (
                '''    if let Some(target_addr) = target.resolve() {
        if let Some(local_addr) = local {
            if local_addr.is_ipv6() && target_addr.is_ipv4() {
                let resolved_target = query_nip_io(target_addr).await?;''',
                '''    if let Some(target_addr) = target.resolve() {
        let target_addr = decode_ip4p(*target_addr);
        if let Some(local_addr) = local {
            if local_addr.is_ipv6() && target_addr.is_ipv4() {
                let resolved_target = query_nip_io(&target_addr).await?;''',
            ),
            (
                '''async fn resolve_target(target: &str) -> ResultType<SocketAddr> {
    tokio::net::lookup_host(target)
        .await?
        .next()
        .context(format!("Failed to look up host for {target}"))
}''',
                '''async fn resolve_target(target: &str) -> ResultType<SocketAddr> {
    let target_clean = check_port(target, crate::config::RENDEZVOUS_PORT);
    let addr = tokio::net::lookup_host(&target_clean)
        .await?
        .next()
        .context(format!("Failed to look up host for {target}"))?;
    Ok(decode_ip4p(addr))
}''',
            ),
            (
                '''async fn test_target(target: &str) -> ResultType<SocketAddr> {
    if let Ok(Ok(s)) = super::timeout(1000, tokio::net::TcpStream::connect(target)).await {
        if let Ok(addr) = s.peer_addr() {
            return Ok(addr);
        }
    }
    resolve_target(target).await
}''',
                '''async fn test_target(target: &str) -> ResultType<SocketAddr> {
    let target_clean = check_port(target, crate::config::RENDEZVOUS_PORT);
    if let Ok(addrs) = tokio::net::lookup_host(&target_clean).await {
        for raw_addr in addrs {
            let addr = decode_ip4p(raw_addr);
            if let Ok(Ok(s)) = super::timeout(1000, tokio::net::TcpStream::connect(addr)).await {
                if let Ok(peer) = s.peer_addr() {
                    return Ok(peer);
                }
            }
        }
    }
    resolve_target(target).await
}''',
            ),
        ],
    )

    # 2. libs/hbb_common/src/config.rs
    patch_file(
        os.path.join(root, "libs/hbb_common/src/config.rs"),
        [
            (
                '''        if !rendezvous_server.contains(':') {
            rendezvous_server = format!("{rendezvous_server}:{RENDEZVOUS_PORT}");
        }''',
                '''        rendezvous_server =
            crate::socket_client::check_port(rendezvous_server, RENDEZVOUS_PORT);''',
            ),
        ],
    )

    # 3. libs/hbb_common/src/tcp.rs
    patch_file(
        os.path.join(root, "libs/hbb_common/src/tcp.rs"),
        [
            (
                "        for remote_addr in lookup_host(&remote_addr).await? {",
                "        for remote_addr in lookup_host(&remote_addr).await? {\n            let remote_addr = crate::socket_client::decode_ip4p(remote_addr);",
            ),
        ],
    )

    # 4. libs/hbb_common/src/websocket.rs
    patch_file(
        os.path.join(root, "libs/hbb_common/src/websocket.rs"),
        [
            (
                '''        } else {
            let disable_nagle = false;
            timeout(
                Duration::from_millis(ms_timeout),
                connect_async_tls_with_config(request, ws_config, disable_nagle, connector),
            )
            .await?
            .map(|(stream, _)| Either::Left(stream))
        };''',
                '''        } else {
            let host = request.uri().host().ok_or_else(|| {
                Error::new(ErrorKind::InvalidInput, "Invalid WebSocket URL: no host")
            })?;
            let port = request
                .uri()
                .port_u16()
                .or_else(|| match request.uri().scheme_str() {
                    Some("wss") => Some(443),
                    Some("ws") => Some(80),
                    _ => None,
                })
                .ok_or_else(|| {
                    Error::new(ErrorKind::InvalidInput, "Invalid WebSocket URL scheme")
                })?;
            let target = format!("{host}:{port}");
            timeout(Duration::from_millis(ms_timeout), async {
                let mut tcp_stream = None;
                let mut last_err = None;
                for raw_addr in tokio::net::lookup_host(&target).await? {
                    let addr = crate::socket_client::decode_ip4p(raw_addr);
                    match TcpStream::connect(addr).await {
                        Ok(s) => {
                            tcp_stream = Some(s);
                            break;
                        }
                        Err(e) => last_err = Some(e),
                    }
                }
                let tcp_stream = tcp_stream.ok_or_else(|| {
                    last_err.unwrap_or_else(|| {
                        Error::new(ErrorKind::NotFound, format!("Failed to resolve {target}"))
                    })
                })?;
                Ok::<_, anyhow::Error>(
                    client_async_tls_with_config(request, tcp_stream, ws_config, connector)
                        .await
                        .map(|(stream, _)| Either::Left(stream)),
                )
            })
            .await??
        };''',
            ),
        ],
    )

    # 5. src/hbbs_http/http_client.rs
    patch_file(
        os.path.join(root, "src/hbbs_http/http_client.rs"),
        [
            (
                "macro_rules! configure_http_client! {",
                '''struct Ip4pDnsResolver;

impl reqwest::dns::Resolve for Ip4pDnsResolver {
    fn resolve(&self, name: reqwest::dns::Name) -> reqwest::dns::Resolving {
        let host = name.as_str().to_owned();
        Box::pin(async move {
            let addrs = hbb_common::tokio::net::lookup_host((host.as_str(), 0)).await?;
            let mapped: Vec<std::net::SocketAddr> = addrs
                .map(hbb_common::socket_client::decode_ip4p)
                .collect();
            let iter: reqwest::dns::Addrs = Box::new(mapped.into_iter());
            Ok(iter)
        })
    }
}

macro_rules! configure_http_client! {''',
            ),
            (
                "        let mut builder = $builder.no_proxy();",
                "        let mut builder = $builder.no_proxy().dns_resolver(std::sync::Arc::new(Ip4pDnsResolver));",
            ),
        ],
    )

    # 6. src/common.rs
    patch_file(
        os.path.join(root, "src/common.rs"),
        [
            (
                '''    if !api.is_empty() {
        return api.to_owned();
    }
    let s0 = get_custom_rendezvous_server(custom);''',
                '''    if !api.is_empty() {
        if let Some(rest) = api.strip_prefix("ip4ps://").or_else(|| api.strip_prefix("IP4PS://")) {
            return format!("https://{rest}");
        }
        if let Some(rest) = api.strip_prefix("ip4p://").or_else(|| api.strip_prefix("IP4P://")) {
            return format!("http://{rest}");
        }
        return api.to_owned();
    }
    let s0 = get_custom_rendezvous_server(custom);
    let s0 = hbb_common::socket_client::strip_ip4p_scheme(&s0).to_string();''',
            ),
        ],
    )


if __name__ == "__main__":
    main()
