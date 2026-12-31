//! Only the host can select credentials and IF-MIB indexes. No remote OIDs.
use super::{private_text, valid_name};
use anyhow::{Context, Result, bail, ensure};
use serde::Deserialize;
use serde_json::json;
use snmpify::{
    Oid, Value,
    client::{Client, Community, Credentials as Auth, Options},
    usm::{AuthProtocol, PrivProtocol, UsmUser},
};
use std::{
    collections::BTreeMap,
    net::{IpAddr, SocketAddr},
    path::PathBuf,
    time::Duration,
};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Target {
    version: String,
    config_dir: PathBuf,
    #[serde(default)]
    interfaces: BTreeMap<String, u32>,
}

impl Target {
    pub fn validate(&self, ip: IpAddr) -> Result<()> {
        let ip = ip.to_canonical();
        ensure!(
            !ip.is_loopback()
                && !ip.is_unspecified()
                && !ip.is_multicast()
                && match ip {
                    IpAddr::V4(a) => !a.is_link_local() && !a.is_broadcast(),
                    IpAddr::V6(a) => !a.is_unicast_link_local(),
                },
            "Expected a unicast target"
        );
        ensure!(
            self.config_dir.is_absolute(),
            "Expected an absolute profile path"
        );
        ensure!(
            self.interfaces.len() <= 32
                && self
                    .interfaces
                    .iter()
                    .all(|(k, i)| valid_name(k) && (1..=i32::MAX as u32).contains(i)),
            "Invalid interface name or index"
        );
        self.auth()?;
        Ok(())
    }
    fn auth(&self) -> Result<Auth> {
        credentials(
            &self.version,
            &private_text(&self.config_dir.join("snmp.conf"))?,
        )
    }
}

// Accept the provisioning subset used by the earlier agent. Never execute includes.
fn credentials(version: &str, contents: &str) -> Result<Auth> {
    let mut entries = BTreeMap::new();
    for line in contents
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
    {
        let (key, val) = line
            .split_once(char::is_whitespace)
            .context("Invalid snmp.conf line")?;
        let val = val.trim();
        ensure!(
            !val.is_empty() && entries.insert(key, val).is_none(),
            "Empty or duplicate SNMP setting"
        );
    }
    let get = |key: &str| {
        entries
            .get(key)
            .copied()
            .context("Missing SNMP profile field")
    };
    match version {
        "2c" => {
            ensure!(entries.len() == 1, "Expected defCommunity only");
            Ok(Community::v2c(get("defCommunity")?).into())
        }
        "3" => {
            ensure!(
                entries.len() == 6 && get("defSecurityLevel")?.eq_ignore_ascii_case("authPriv"),
                "Expected six SNMPv3 authPriv settings"
            );
            let alg = match get("defAuthType")?
                .to_ascii_uppercase()
                .replace('-', "")
                .as_str()
            {
                "SHA" | "SHA1" => AuthProtocol::Sha1,
                "SHA224" => AuthProtocol::Sha224,
                "SHA256" => AuthProtocol::Sha256,
                "SHA384" => AuthProtocol::Sha384,
                "SHA512" => AuthProtocol::Sha512,
                _ => bail!("Unsupported SNMP authentication protocol"),
            };
            ensure!(
                matches!(
                    get("defPrivType")?
                        .to_ascii_uppercase()
                        .replace('-', "")
                        .as_str(),
                    "AES" | "AES128"
                ),
                "Expected AES-128 privacy"
            );
            let user = get("defSecurityName")?;
            let a = get("defAuthPassphrase")?;
            let p = get("defPrivPassphrase")?;
            ensure!(
                user.len() <= 32 && a.len() >= 8 && p.len() >= 8,
                "Invalid SNMPv3 credential lengths"
            );
            Ok(UsmUser::new(user)
                .with_auth(alg, a)?
                .with_privacy(PrivProtocol::Aes128, p)?
                .into())
        }
        _ => bail!("Use version 3 or 2c"),
    }
}

fn counters(name: &str, values: [&Value; 3]) -> Option<serde_json::Value> {
    match values {
        [
            Value::OctetString(actual),
            Value::Counter64(rx),
            Value::Counter64(tx),
        ] if *actual == name.as_bytes() && *rx <= i64::MAX as u64 && *tx <= i64::MAX as u64 => {
            Some(json!({"name":name,"rx":rx,"tx":tx}))
        }
        _ => None,
    }
}

pub async fn poll(ip: IpAddr, target: &Target) -> Result<(u32, Vec<serde_json::Value>)> {
    let addr = SocketAddr::new(ip, 161);
    let client = Client::connect(&addr.to_string(), target.auth()?)
        .await?
        .with_options(Options {
            timeout: Duration::from_secs(2),
            // A single lost UDP response shouldn't produce a device outage.
            retries: 1,
            ..Default::default()
        });
    let Value::TimeTicks(ticks) = client.get_one("1.3.6.1.2.1.1.3.0").await? else {
        bail!("Missing sysUpTime")
    };
    let mut ports = vec![];
    let interfaces: Vec<_> = target.interfaces.iter().collect();
    for group in interfaces.chunks(6) {
        let mut oids = Vec::<Oid>::new();
        for (_, index) in group {
            for col in [1, 6, 10] {
                oids.push(format!("1.3.6.1.2.1.31.1.1.1.{col}.{index}").parse()?);
            }
        }
        let Ok(bindings) = client.get(&oids).await else {
            continue;
        };
        if bindings.len() != oids.len() || !bindings.iter().map(|b| &b.oid).eq(&oids) {
            continue;
        }
        for ((name, _), row) in group.iter().zip(bindings.as_chunks::<3>().0) {
            if let Some(port) = counters(name, [&row[0].value, &row[1].value, &row[2].value]) {
                ports.push(port)
            }
        }
    }
    Ok((ticks, ports))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn profile() {
        let example = "defSecurityName example\ndefSecurityLevel authPriv\ndefAuthType SHA\ndefAuthPassphrase test-only-1\ndefPrivType AES\ndefPrivPassphrase test-only-2";
        assert!(credentials("3", example).is_ok());
        assert!(credentials("3", &example.replace("SHA", "SHA-256")).is_ok());
        for bad in [
            example.replace("authPriv", "authNoPriv"),
            example.replace("AES", "DES"),
            example.replace("test-only-2", "short"),
            example.replace("SHA", "MD5"),
        ] {
            assert!(credentials("3", &bad).is_err())
        }
        assert!(credentials("3", "defCommunity example").is_err());
        assert!(credentials("2c", "defCommunity example").is_ok());
    }
    #[test]
    fn port_match() {
        let n = Value::OctetString(b"uplink".to_vec());
        let v = Value::Counter64(0);
        assert_eq!(counters("uplink", [&n, &v, &v]).unwrap()["rx"], 0);
        assert!(counters("old", [&n, &v, &v]).is_none());
        assert!(counters("uplink", [&n, &v, &Value::Counter64(u64::MAX)]).is_none());
    }
}

#[cfg(test)]
#[tokio::test]
#[ignore = "requires an approved local targets JSON and live devices"]
async fn live_profiles() {
    let file = std::env::var("TOD_TEST_TARGETS").unwrap();
    let targets: BTreeMap<IpAddr, Target> =
        serde_json::from_slice(&std::fs::read(file).unwrap()).unwrap();
    assert!(!targets.is_empty());
    for (ip, t) in targets {
        t.validate(ip).unwrap();
        match poll(ip, &t).await {
            Ok((ticks, ports)) => {
                println!("{ip} uptime {ticks}, {} ports", ports.len());
                assert_eq!(ports.len(), t.interfaces.len());
            }
            Err(e) => panic!("SNMP failed for {ip}: {e}"),
        }
    }
}
