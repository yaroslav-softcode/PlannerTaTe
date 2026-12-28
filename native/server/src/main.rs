//! Постоянный помощник распознавания речи для PlannerTaTe (ПК).
//! Запуск: tinyasr-server.exe <en-ru-uk.tzf> <silero_vad.onnx>
//! Протокол — построчный JSON по stdin/stdout (ответ на каждую строку-запрос):
//!   {"cmd":"new","lang":"ru"}          -> {"ok":true}  | {"ok":false,"error":"..."}
//!   {"cmd":"push","pcm":"<base64>"}    -> {"ok":true,"events":[...]}   (float32 LE, 16 кГц моно)
//!   {"cmd":"finish"}                   -> {"ok":true,"events":[...]}   (дожидается финального разбора)
//!   {"cmd":"quit"}                     -> {"ok":true} и выход
//! При старте печатает {"ok":true,"ready":true,"version":10,"langs":["en","ru","uk"]}.
//! События — тот же формат, что у tinyasr (commit/replace/partial/eou), как в телефонном мосте.

use base64::Engine;
use std::io::{BufRead, Write};
use tinyasr::{Event, Models, Options, Session};

fn out(line: &str) {
    let so = std::io::stdout();
    let mut l = so.lock();
    let _ = writeln!(l, "{}", line);
    let _ = l.flush();
}

fn esc(s: &str, o: &mut String) {
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
            c => o.push(c),
        }
    }
    o.push('"');
}

fn push_fixed(o: &mut String, v: f32, dp: u32) {
    if !v.is_finite() {
        o.push_str(if dp == 3 { "0.000" } else { "0.00" });
        return;
    }
    let scale = if dp == 3 { 1000.0f64 } else { 100.0f64 };
    let mut n = v as f64 * scale;
    if n < 0.0 {
        o.push('-');
        n = -n;
    }
    let scaled = (n + 0.5) as u64;
    let div = if dp == 3 { 1000 } else { 100 };
    o.push_str(&(scaled / div).to_string());
    o.push('.');
    let frac = scaled % div;
    if dp == 3 {
        o.push_str(&format!("{:03}", frac));
    } else {
        o.push_str(&format!("{:02}", frac));
    }
}

fn words(ws: &[tinyasr::Word], o: &mut String) {
    o.push('[');
    for (i, w) in ws.iter().enumerate() {
        if i > 0 {
            o.push(',');
        }
        o.push_str("{\"text\":");
        esc(&w.text, o);
        o.push_str(",\"start\":");
        push_fixed(o, w.start, 2);
        o.push_str(",\"end\":");
        push_fixed(o, w.end, 2);
        if w.join {
            o.push_str(",\"join\":true");
        }
        o.push('}');
    }
    o.push(']');
}

fn events_json(ev: &[Event]) -> String {
    let mut o = String::from("[");
    for (i, e) in ev.iter().enumerate() {
        if i > 0 {
            o.push(',');
        }
        match e {
            Event::Commit(w) => {
                o.push_str("{\"type\":\"commit\",\"words\":");
                words(w, &mut o);
                o.push('}');
            }
            Event::Replace(w) => {
                o.push_str("{\"type\":\"replace\",\"words\":");
                words(w, &mut o);
                o.push('}');
            }
            Event::Partial { open, tail } => {
                o.push_str("{\"type\":\"partial\",\"open\":");
                words(open, &mut o);
                o.push_str(",\"tail\":");
                words(tail, &mut o);
                o.push('}');
            }
            Event::Eou { at, p } => {
                o.push_str("{\"type\":\"eou\",\"at\":");
                push_fixed(&mut o, *at, 2);
                o.push_str(",\"p\":");
                push_fixed(&mut o, *p, 3);
                o.push('}');
            }
        }
    }
    o.push(']');
    o
}

fn err_json(e: &str) -> String {
    let mut s = String::from("{\"ok\":false,\"error\":");
    esc(e, &mut s);
    s.push('}');
    s
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 3 {
        out(&err_json("usage: tinyasr-server <model.tzf> <silero_vad.onnx>"));
        std::process::exit(2);
    }
    let models: &'static Models = match Models::load_file(&args[1], &args[2]) {
        Ok(m) => Box::leak(Box::new(m)),
        Err(e) => {
            out(&err_json(&format!("load failed: {e}")));
            std::process::exit(1);
        }
    };
    // языки модели берём из её же списка (en, ru, uk)
    let langs: Vec<String> = models.langs().iter().map(|l| l.to_string()).collect();
    let mut ready = String::from("{\"ok\":true,\"ready\":true,\"version\":");
    ready.push_str(&tinyasr::version().to_string());
    ready.push_str(",\"langs\":");
    let mut la = String::from("[");
    for (i, l) in langs.iter().enumerate() {
        if i > 0 {
            la.push(',');
        }
        esc(l, &mut la);
    }
    la.push(']');
    ready.push_str(&la);
    ready.push('}');
    out(&ready);

    let stdin = std::io::stdin();
    let mut session: Option<Session<'static>> = None;
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(l) => l,
            Err(_) => break,
        };
        if line.trim().is_empty() {
            continue;
        }
        let v: serde_json::Value = match serde_json::from_str(&line) {
            Ok(v) => v,
            Err(e) => {
                out(&err_json(&format!("bad json: {e}")));
                continue;
            }
        };
        let cmd = v["cmd"].as_str().unwrap_or("");
        match cmd {
            "new" => {
                let lang = v["lang"].as_str().unwrap_or("");
                match Session::new(models, lang, Options::default()) {
                    Ok(s) => {
                        session = Some(s);
                        out("{\"ok\":true}");
                    }
                    Err(e) => {
                        session = None;
                        out(&err_json(&e));
                    }
                }
            }
            "push" => {
                let s = match session.as_mut() {
                    Some(s) => s,
                    None => {
                        out(&err_json("no session"));
                        continue;
                    }
                };
                let b64 = v["pcm"].as_str().unwrap_or("");
                let bytes = match base64::engine::general_purpose::STANDARD.decode(b64) {
                    Ok(b) => b,
                    Err(e) => {
                        out(&err_json(&format!("bad base64: {e}")));
                        continue;
                    }
                };
                let n = bytes.len() / 4;
                let mut pcm = Vec::with_capacity(n);
                for i in 0..n {
                    pcm.push(f32::from_le_bytes([
                        bytes[i * 4],
                        bytes[i * 4 + 1],
                        bytes[i * 4 + 2],
                        bytes[i * 4 + 3],
                    ]));
                }
                let ev = s.push(&pcm);
                out(&format!("{{\"ok\":true,\"events\":{}}}", events_json(&ev)));
            }
            "finish" => {
                match session.take() {
                    Some(mut s) => {
                        let ev = s.finish();
                        out(&format!("{{\"ok\":true,\"events\":{}}}", events_json(&ev)));
                    }
                    None => out("{\"ok\":true,\"events\":[]}"),
                }
            }
            "quit" => {
                out("{\"ok\":true}");
                break;
            }
            _ => out(&err_json(&format!("unknown cmd: {cmd}"))),
        }
    }
}
