//! Charts use the same UTC time_bucket boundaries as the metrics API.
use super::*;
use chrono::DateTime;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Clone, Copy)]
struct Range {
    hours: i64,
    seconds: i64,
}
const RANGES: [Range; 3] = [
    Range {
        hours: 1,
        seconds: 60,
    },
    Range {
        hours: 6,
        seconds: 300,
    },
    Range {
        hours: 24,
        seconds: 900,
    },
];

#[derive(Default, Clone, Copy)]
struct Point {
    average: [Option<f64>; 2],
    peak: [Option<f64>; 2],
}

struct Series {
    points: Vec<Point>,
    start: i64,
    range: Range,
}

fn number(value: &serde_json::Value) -> Option<f64> {
    value
        .as_f64()
        .or_else(|| value.as_str()?.parse().ok())
        .filter(|n| n.is_finite() && *n >= 0.)
}

impl Series {
    fn read(
        rows: &[serde_json::Value],
        range: Range,
        end: i64,
        interface: Option<&str>,
    ) -> Result<Self> {
        let first = (end - range.hours * 3600) / range.seconds;
        let last = (end - 1) / range.seconds;
        let mut points = vec![Point::default(); (last - first + 1) as usize];
        for row in rows {
            if let Some(name) = interface {
                ensure!(
                    row["interface"].as_str() == Some(name),
                    "Unexpected interface"
                );
            }
            let at =
                DateTime::parse_from_rfc3339(row["bucket"].as_str().unwrap_or(""))?.timestamp();
            let i = at.div_euclid(range.seconds) - first;
            let Some(p) = points.get_mut(i as usize) else {
                continue;
            };
            if interface.is_some() {
                p.average = [number(&row["avg_rx_bps"]), number(&row["avg_tx_bps"])];
                p.peak = [number(&row["max_rx_bps"]), number(&row["max_tx_bps"])];
            } else {
                p.average = [number(&row["avg_cpu"]), number(&row["avg_mem_pct"])];
                p.peak = [number(&row["max_cpu"]), p.average[1]];
            }
        }
        Ok(Self {
            points,
            start: first * range.seconds,
            range,
        })
    }

    fn label(&self, i: usize) -> String {
        DateTime::from_timestamp(self.start + i as i64 * self.range.seconds, 0)
            .unwrap()
            .format("%m-%d %H:%M")
            .to_string()
    }
}

fn rate(n: Option<f64>, traffic: bool) -> String {
    let Some(v) = n else { return "—".into() };
    if !traffic {
        return format!("{v:.0}%");
    }
    for (div, unit) in [(1e12, "Tb/s"), (1e9, "Gb/s"), (1e6, "Mb/s"), (1e3, "kb/s")] {
        if v >= div {
            return format!("{:.2} {unit}", v / div);
        }
    }
    format!("{v:.0} b/s")
}

fn bar(value: Option<f64>, max: f64, height: usize, level: usize) -> char {
    let Some(v) = value else { return ' ' };
    let cells = if v == 0. || max == 0. {
        0
    } else {
        (v / max * (height * 8) as f64).ceil() as usize
    };
    if cells == 0 && level == 0 {
        return '·';
    }
    [' ', '▁', '▂', '▃', '▄', '▅', '▆', '▇', '█'][cells.saturating_sub(level * 8).min(8)]
}

fn scales(points: &[Point], separate: bool) -> [f64; 2] {
    let peaks: [f64; 2] = std::array::from_fn(|side| {
        points
            .iter()
            .filter_map(|p| p.average[side])
            .fold(0., f64::max)
    });
    if separate {
        peaks
    } else {
        [peaks[0].max(peaks[1]); 2]
    }
}

fn draw(
    series: &Series,
    cursor: usize,
    title: &str,
    traffic: bool,
    beacon: bool,
    separate: bool,
) -> Result<()> {
    let (w, h) = terminal::size()?;
    let mut out = io::stdout();
    queue!(out, MoveTo(0, 0), Clear(ClearType::All))?;
    if w < 36 || h < 14 {
        execute!(out, Print(clean("Resize to 36×14 or larger · Esc back", w)))?;
        return Ok(());
    }
    let height = usize::from((h - 10) / 2).clamp(2, 12);
    let len = series.points.len();
    let width = usize::from(w - 3).min(len);
    let left = cursor.saturating_sub(width / 2).min(len - width);
    let maxima = if traffic {
        scales(&series.points, separate)
    } else {
        [100.; 2]
    };
    let names = if traffic {
        ["RX", "TX"]
    } else {
        ["CPU", "Memory"]
    };
    let scale = if separate {
        "independent scales"
    } else {
        "shared scale"
    };
    let range = series.range;
    queue!(
        out,
        Print(clean(title, w)),
        MoveTo(0, 1),
        Print(clean(
            &format!(
                "{}h · {}m averages · {scale} · gap = missing · dot = zero",
                range.hours,
                range.seconds / 60
            ),
            w
        ))
    )?;
    for (side, name) in names.iter().enumerate() {
        let y = (3 + side * (height + 2)) as u16;
        let color = match (beacon, side) {
            (true, 0) => Color::DarkBlue,
            (true, _) => Color::DarkMagenta,
            (false, 0) => Color::Cyan,
            _ => Color::Yellow,
        };
        let max = maxima[side];
        let axis = rate(Some(max), traffic);
        let current = rate(series.points[cursor].average[side], traffic);
        let peak = rate(
            series
                .points
                .iter()
                .filter_map(|p| p.peak[side])
                .reduce(f64::max),
            traffic,
        );
        let label = if !traffic && side == 1 {
            "highest average"
        } else {
            "peak"
        };
        queue!(
            out,
            MoveTo(0, y),
            SetForegroundColor(color),
            Print(clean(
                &format!("{name}  {current}   {label} {peak}   scale {axis}"),
                w
            ))
        )?;
        for level in 0..height {
            let line: String = series.points[left..left + width]
                .iter()
                .map(|p| bar(p.average[side], max, height, level))
                .collect();
            queue!(out, MoveTo(1, y + (height - level) as u16), Print(line))?;
        }
        queue!(
            out,
            MoveTo((cursor - left + 1) as u16, y + height as u16 + 1),
            Print("▲"),
            ResetColor
        )?;
    }
    let last_sample = series
        .points
        .iter()
        .rposition(|p| p.average.iter().any(Option::is_some));
    let hint = match last_sample {
        None if traffic => "No traffic samples · choose another interface or range".into(),
        None => "No health samples · try another range".into(),
        Some(i) if i + 1 < len => format!("Last sample {} UTC", series.label(i)),
        _ => format!(
            "{} ── {} UTC",
            series.label(left),
            series.label(left + width - 1)
        ),
    };
    let position = if cursor + 1 == len {
        "latest"
    } else {
        "paused"
    };
    queue!(
        out,
        MoveTo(0, h - 3),
        Print(clean(
            &format!(
                "{} UTC · {position} {}/{}",
                series.label(cursor),
                cursor + 1,
                len
            ),
            w
        )),
        MoveTo(0, h - 2),
        Print(clean(&hint, w)),
        MoveTo(0, h - 1),
        Print(clean(
            if w < 73 && traffic {
                "←→ End Live 1/6/d z Scale Esc Back"
            } else if w < 73 {
                "←→ Inspect End Live 1/6/d Esc Back"
            } else if traffic {
                "←→ Inspect  End Live  1/6/d Range  z Scale  r Reload  t Theme  Esc Back"
            } else {
                "←→ Inspect  End Live  1/6/d Range  r Reload  t Theme  Esc Back"
            },
            w
        ))
    )?;
    out.flush()?;
    Ok(())
}

pub(super) fn show(
    client: &Client,
    opts: &Options,
    device: Uuid,
    host: &str,
    interface: Option<&str>,
    beacon: &mut bool,
) -> Result<()> {
    let mut range = RANGES[0];
    let mut separate = false;
    let title = format!(
        "{} · {host}",
        interface.map_or_else(|| "Health".into(), |name| format!("Traffic · {name}"))
    );
    'reload: loop {
        let end = SystemTime::now().duration_since(UNIX_EPOCH)?.as_secs() as i64;
        let path = if interface.is_some() {
            "interfaces"
        } else {
            "health"
        };
        let mut url = opts.server.join(&format!(
            "/api/tenants/{}/devices/{device}/metrics/{path}",
            opts.tenant
        ))?;
        url.query_pairs_mut()
            .append_pair("start", &(end - range.hours * 3600).to_string())
            .append_pair("end", &end.to_string());
        if let Some(name) = interface {
            url.query_pairs_mut().append_pair("interface", name);
        }
        let rows: Vec<serde_json::Value> = get(client, opts, url)?;
        let series = Series::read(&rows, range, end, interface)?;
        let last = series.points.len() - 1;
        let mut cursor = last;
        let next = Instant::now() + Duration::from_secs(opts.refresh_seconds);
        loop {
            draw(
                &series,
                cursor,
                &title,
                interface.is_some(),
                *beacon,
                separate,
            )?;
            if cursor == last && !event::poll(next.saturating_duration_since(Instant::now()))? {
                continue 'reload;
            }
            let Event::Key(k) = event::read()? else {
                continue;
            };
            if k.kind == KeyEventKind::Release {
                continue;
            }
            match k.code {
                KeyCode::Esc | KeyCode::Char('q') => return Ok(()),
                KeyCode::Char('c') if k.modifiers.contains(KeyModifiers::CONTROL) => return Ok(()),
                KeyCode::Left => cursor = cursor.saturating_sub(1),
                KeyCode::Right => cursor = (cursor + 1).min(last),
                KeyCode::Home => cursor = 0,
                KeyCode::End | KeyCode::Char('r') => continue 'reload,
                KeyCode::Char('z') if interface.is_some() => separate = !separate,
                KeyCode::Char('t') => *beacon = !*beacon,
                KeyCode::Char(c @ ('1' | '6' | 'd')) => {
                    range = RANGES[match c {
                        '1' => 0,
                        '6' => 1,
                        _ => 2,
                    }];
                    continue 'reload;
                }
                _ => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn partial_windows_keep_bucket_alignment() {
        for (range, len) in RANGES.into_iter().zip([61, 73, 97]) {
            let end = range.hours * 3600 + 1;
            let rows = [
                json!({"bucket":"1970-01-01T01:00:00+01:00","avg_cpu":1,"avg_mem_pct":0,"max_cpu":7}),
            ];
            let series = Series::read(&rows, range, end, None).unwrap();
            assert_eq!(series.points.len(), len);
            assert_eq!(series.points[0].average, [Some(1.), Some(0.)]);
            assert_eq!(series.points[0].peak, [Some(7.), Some(0.)]);
            assert_eq!(series.label(0), "01-01 00:00");
            assert_eq!(series.points[len - 1].average, [None, None]);
        }
        assert_eq!(number(&json!("NaN")), None);
        assert_eq!(number(&json!(-1)), None);
    }

    #[test]
    fn scale_toggle_preserves_rates() {
        let points = [Point {
            average: [Some(100.), Some(1.)],
            peak: [Some(150.), Some(2.)],
        }];
        assert_eq!(scales(&points, false), [100., 100.]);
        assert_eq!(scales(&points, true), [100., 1.]);
        assert_eq!(points[0].peak[0], Some(150.));
    }
    #[test]
    fn gaps_zero_and_peak_are_independent() {
        let data = [
            json!({"bucket":"1970-01-01T00:01:00Z","interface":"a","avg_rx_bps":0,"max_rx_bps":1200,"avg_tx_bps":"42.5"}),
        ];
        let s = Series::read(&data, RANGES[0], 3600, Some("a")).unwrap();
        assert_eq!(s.points.len(), 60);
        assert_eq!(s.points[0].average, [None, None]);
        assert_eq!(s.points[1].average, [Some(0.), Some(42.5)]);
        assert_eq!(s.points[1].peak, [Some(1200.), None]);
        assert_eq!(s.points[59].average, [None, None]);
        assert!(Series::read(&data, RANGES[0], 3600, Some("b")).is_err());
        assert_eq!(bar(None, 100., 4, 0), ' ');
        assert_eq!(bar(Some(0.), 100., 4, 0), '·');
        assert_eq!(bar(Some(100.), 100., 4, 3), '█');
        assert_eq!(rate(Some(1e6), true), "1.00 Mb/s");
    }
}
