use super::{Config, Denied, private_text};
use anyhow::{Context, Result, bail, ensure};
use base64::{Engine, engine::general_purpose::URL_SAFE_NO_PAD};
use flate2::{Compression, write::GzEncoder};
use reqwest::{Certificate, Client, StatusCode, Url, redirect::Policy};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{self, Write},
    time::Duration,
};

#[cfg(unix)]
use std::{fs::OpenOptions, os::unix::fs::OpenOptionsExt};

fn origin(value: &str) -> Result<Url> {
    let url = Url::parse(value).map_err(|_| anyhow::anyhow!("Invalid origin"))?;
    ensure!(
        url.scheme() == "https"
            && url.host_str().is_some()
            && url.username().is_empty()
            && url.password().is_none()
            && url.query().is_none()
            && url.fragment().is_none()
            && url.path() == "/",
        "Expected a bare HTTPS origin"
    );
    Ok(url)
}

pub struct Server {
    client: Client,
    base: Url,
}
impl Server {
    pub fn new(c: &Config) -> Result<Self> {
        let mut base = origin(&c.origin)?;
        base.set_path(&format!(
            "/api/{}/{}",
            if c.managed { "agents" } else { "remote-checks" },
            c.id
        ));
        let mut builder = Client::builder()
            .https_only(true)
            .redirect(Policy::none())
            .no_proxy()
            .timeout(Duration::from_secs(15));
        if let Some(path) = &c.ca_file {
            let certs = Certificate::from_pem_bundle(&fs::read(path)?)?;
            ensure!(!certs.is_empty(), "No private trust certificates");
            builder = builder.tls_built_in_root_certs(false);
            for cert in certs {
                builder = builder.add_root_certificate(cert);
            }
        }
        Ok(Self {
            client: builder.build()?,
            base,
        })
    }
    pub async fn post(&self, c: &Config, path: &str, data: &Value) -> Result<Value> {
        self.send(path, data, private_text(&c.token_file)?.trim())
            .await
    }
    fn request(&self, path: &str, data: &Value) -> Result<reqwest::RequestBuilder> {
        let request = self.client.post(format!("{}{path}", self.base));
        if path != "/events" {
            return Ok(request.json(data));
        }

        const MAX_BYTES: usize = 512 * 1024;
        let events = data["events"].as_array().context("Missing event list")?;
        ensure!(events.len() <= 500, "Too many events");
        // Cap the entire JSON envelope before compression, even for repetitive data.
        let mut buf = vec![0; MAX_BYTES];
        let mut remaining = buf.as_mut_slice();
        serde_json::to_writer(&mut remaining, data).context("Oversized event batch")?;
        let used = MAX_BYTES - remaining.len();
        let mut gzip = GzEncoder::new(Vec::new(), Compression::fast());
        gzip.write_all(&buf[..used])?;
        let body = gzip.finish()?;
        ensure!(body.len() <= MAX_BYTES, "Oversized compressed event batch");
        Ok(request
            .header("Content-Type", "application/json")
            .header("Content-Encoding", "gzip")
            .body(body))
    }

    async fn send(&self, path: &str, data: &Value, token: &str) -> Result<Value> {
        let mut response = self
            .request(path, data)?
            .header("Authorization", format!("Agent {token}"))
            .send()
            .await
            .context("HTTPS request failed")?;
        match response.status() {
            StatusCode::UNAUTHORIZED | StatusCode::FORBIDDEN => return Err(Denied.into()),
            StatusCode::OK => (),
            status => bail!("TOD returned {status}"),
        }
        let mut bytes = Vec::new();
        while let Some(chunk) = response.chunk().await? {
            ensure!(bytes.len() + chunk.len() <= 65536, "Oversized response");
            bytes.extend_from_slice(&chunk);
        }
        Ok(serde_json::from_slice(&bytes)?)
    }
    pub async fn pair(&self, c: &Config, stdin: bool, supplied: Option<String>) -> Result<()> {
        ensure!(c.managed, "Only managed agents use pairing");
        ensure!(
            !c.token_file.try_exists()?,
            "Token already exists. Use a fresh path for a new agent."
        );
        let code = if let Some(code) = supplied {
            code
        } else if stdin {
            let mut s = String::new();
            io::BufRead::read_line(&mut io::Read::take(io::stdin().lock(), 130), &mut s)?;
            s
        } else {
            rpassword::prompt_password("One-time pairing code: ")?
        };
        let code = code.trim();
        ensure!(
            (32..=128).contains(&code.len())
                && code
                    .bytes()
                    .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'_')),
            "Invalid pairing code format"
        );
        let mut bytes = [0u8; 32];
        getrandom::fill(&mut bytes).map_err(|_| anyhow::anyhow!("Random source unavailable"))?;
        let token = URL_SAFE_NO_PAD.encode(bytes);
        let digest = format!("{:x}", Sha256::digest(token.as_bytes()));
        #[cfg(windows)]
        let mut file = super::windows::new_token(&c.token_file)?;
        #[cfg(unix)]
        let mut file = OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(&c.token_file)?;
        file.write_all(token.as_bytes())?;
        file.sync_all()?;
        match self.send("/pair", &json!({"digest":digest}), code).await {
            Ok(result) if result["paired"] == true => {
                println!("Paired.");
                Ok(())
            }
            Err(e) if e.is::<Denied>() => {
                fs::remove_file(&c.token_file)?;
                bail!("Invalid or expired code")
            }
            _ => bail!(
                "Pairing unconfirmed. Token retained. Check enrollment in TOD before retrying."
            ),
        }
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn https_only() {
        for s in [
            "http://localhost",
            "https://user:password@server",
            "https://host/a",
            "https://host?x",
            "https://host/#abc",
        ] {
            assert!(origin(s).is_err());
        }
        assert!(origin("https://[::1]:9443").is_ok());
    }

    fn test_server() -> Server {
        Server {
            client: Client::builder().no_proxy().build().unwrap(),
            base: origin("https://tod.example.org")
                .unwrap()
                .join("api/agents/fixture")
                .unwrap(),
        }
    }

    #[test]
    fn gzip_only_for_events() -> Result<()> {
        use reqwest::header::{CONTENT_ENCODING, CONTENT_TYPE};
        use std::io::Read;

        let server = test_server();
        let data = json!({"events":[{"id":"fixture","text":"line\nµ"}]});
        for path in ["", "/pair", "/heartbeat", "/results", "/events"] {
            let req = server.request(path, &data)?.build()?;
            assert_eq!(req.headers()[CONTENT_TYPE], "application/json");
            let wire = req.body().unwrap().as_bytes().unwrap();
            if path == "/events" {
                assert_eq!(req.headers()[CONTENT_ENCODING], "gzip");
                let mut decoded = Vec::new();
                flate2::read::GzDecoder::new(wire).read_to_end(&mut decoded)?;
                assert_eq!(decoded, serde_json::to_vec(&data)?);
                let retry = server.request(path, &data)?.build()?;
                assert_eq!(retry.body().unwrap().as_bytes().unwrap(), wire);
            } else {
                assert!(!req.headers().contains_key(CONTENT_ENCODING));
                assert_eq!(wire, serde_json::to_vec(&data)?);
            }
        }
        Ok(())
    }

    #[test]
    fn event_request_bounds() -> Result<()> {
        let server = test_server();
        let batch = |n| json!({"events":vec![json!({});n]});
        server.request("/events", &batch(500))?.build()?;
        assert!(server.request("/events", &batch(501)).is_err());
        assert!(server.request("/events", &json!({"events":{}})).is_err());

        let envelope = |n| json!({"events":["x".repeat(n)]});
        let n = 512 * 1024 - serde_json::to_vec(&envelope(0))?.len();
        let req = server.request("/events", &envelope(n))?.build()?;
        assert!(req.body().unwrap().as_bytes().unwrap().len() <= 512 * 1024);
        assert!(server.request("/events", &envelope(n + 1)).is_err());
        Ok(())
    }
}
