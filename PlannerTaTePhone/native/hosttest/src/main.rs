//! Проверка модели на ПК: hosttest <model.tzf> <silero_vad.onnx> <audio.f32> <lang>
//! audio.f32 — моно 16 кГц float32 little-endian.

use std::io::Read;
use std::time::Instant;

fn join_words(ws: &[tinyasr::Word]) -> String {
    let mut out = String::new();
    for w in ws {
        if w.join || out.is_empty() {
            out.push_str(&w.text);
        } else {
            out.push(' ');
            out.push_str(&w.text);
        }
    }
    out
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if args.len() < 5 {
        eprintln!("usage: hosttest <model.tzf> <vad.onnx> <audio.f32> <lang>");
        std::process::exit(2);
    }
    let (asr, vad, raw, lang) = (&args[1], &args[2], &args[3], &args[4]);

    let t = Instant::now();
    let models = match tinyasr::Models::load_file(asr, vad) {
        Ok(m) => m,
        Err(e) => {
            eprintln!("load failed: {e}");
            std::process::exit(1);
        }
    };
    println!("loaded in {:.2}s, langs: {:?}", t.elapsed().as_secs_f32(), models.langs());

    let mut bytes = Vec::new();
    std::fs::File::open(raw).expect("open audio").read_to_end(&mut bytes).expect("read audio");
    let n = bytes.len() / 4;
    let mut pcm = vec![0f32; n];
    for i in 0..n {
        pcm[i] = f32::from_le_bytes([bytes[i * 4], bytes[i * 4 + 1], bytes[i * 4 + 2], bytes[i * 4 + 3]]);
    }
    println!("audio: {:.2}s", n as f32 / 16000.0);

    let mut s = match tinyasr::Session::new(&models, lang, tinyasr::Options::default()) {
        Ok(s) => s,
        Err(e) => {
            eprintln!("session failed: {e}");
            std::process::exit(1);
        }
    };
    let mut committed = String::new();
    let mut partial = String::new();
    let mut handle = |ev: Vec<tinyasr::Event>, committed: &mut String, partial: &mut String| {
        for e in ev {
            match e {
                tinyasr::Event::Commit(ws) => {
                    if !committed.is_empty() && !ws.is_empty() {
                        committed.push(' ');
                    }
                    committed.push_str(&join_words(&ws));
                    partial.clear();
                }
                tinyasr::Event::Replace(ws) => {
                    *committed = join_words(&ws);
                    partial.clear();
                }
                tinyasr::Event::Partial { open, tail } => {
                    let a = join_words(&open);
                    let b = join_words(&tail);
                    *partial = match (a.is_empty(), b.is_empty()) {
                        (true, true) => String::new(),
                        (false, true) => a,
                        (true, false) => b,
                        (false, false) => format!("{a} {b}"),
                    };
                }
                tinyasr::Event::Eou { p, .. } => {
                    println!("  [eou p={p:.2}]");
                }
            }
        }
    };

    let t2 = Instant::now();
    for chunk in pcm.chunks(3200) {
        let ev = s.push(chunk);
        handle(ev, &mut committed, &mut partial);
        if !partial.is_empty() {
            println!("  partial: {partial}");
        }
    }
    let ev = s.finish();
    handle(ev, &mut committed, &mut partial);
    println!("decoded in {:.2}s (x{:.1} realtime)", t2.elapsed().as_secs_f32(), (n as f32 / 16000.0) / t2.elapsed().as_secs_f32().max(0.001));
    println!("FINAL: {committed}");
}
