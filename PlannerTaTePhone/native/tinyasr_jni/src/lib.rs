//! JNI-мост tinyasr для PlannerTaTePhone (com.plannertate.phone.TinyAsr).
//! Распознавание: модели грузятся один раз (load_file), сессии — на каждую запись голоса.
//! События возвращаются в Kotlin строкой JSON — тот же формат, что у C API tinyasr.

use jni::objects::{JClass, JFloatArray, JString};
use jni::sys::{jint, jlong, jstring};
use jni::JNIEnv;
use std::sync::Mutex;

static LAST_ERROR: Mutex<String> = Mutex::new(String::new());

fn set_err(e: &str) {
    if let Ok(mut g) = LAST_ERROR.lock() {
        *g = e.to_string();
    }
}

fn get_string(env: &mut JNIEnv, s: &JString) -> Option<String> {
    env.get_string(s).ok().map(|x| x.into())
}

fn to_jstring(env: &mut JNIEnv, s: String) -> jstring {
    env.new_string(s)
        .map(|js| js.into_raw())
        .unwrap_or(std::ptr::null_mut())
}

fn events_jstring(env: &mut JNIEnv, ev: &[tinyasr::Event]) -> jstring {
    to_jstring(env, events_json(ev))
}

struct ModelsBox {
    models: tinyasr::Models,
}

// Указатель на Models хранится рядом с сессией: Kotlin гарантирует, что модели
// живут дольше любой сессии (модели загружаются один раз на процесс).
struct SessionBox {
    _models: *const tinyasr::Models,
    session: tinyasr::Session<'static>,
}

unsafe impl Send for SessionBox {}

fn esc(s: &str, o: &mut String) {
    o.push('"');
    for c in s.chars() {
        match c {
            '"' => o.push_str("\\\""),
            '\\' => o.push_str("\\\\"),
            '\n' => o.push_str("\\n"),
            c if (c as u32) < 0x20 => {
                o.push_str(&format!("\\u{:04x}", c as u32));
            }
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

fn events_json(ev: &[tinyasr::Event]) -> String {
    let mut o = String::from("[");
    for (i, e) in ev.iter().enumerate() {
        if i > 0 {
            o.push(',');
        }
        match e {
            tinyasr::Event::Commit(w) => {
                o.push_str("{\"type\":\"commit\",\"words\":");
                words(w, &mut o);
                o.push('}');
            }
            tinyasr::Event::Replace(w) => {
                o.push_str("{\"type\":\"replace\",\"words\":");
                words(w, &mut o);
                o.push('}');
            }
            tinyasr::Event::Partial { open, tail } => {
                o.push_str("{\"type\":\"partial\",\"open\":");
                words(open, &mut o);
                o.push_str(",\"tail\":");
                words(tail, &mut o);
                o.push('}');
            }
            tinyasr::Event::Eou { at, p } => {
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

#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeVersion(
    _env: JNIEnv,
    _c: JClass,
) -> jint {
    tinyasr::version() as jint
}

#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeLastError(
    mut env: JNIEnv,
    _c: JClass,
) -> jstring {
    let s = LAST_ERROR.lock().map(|g| g.clone()).unwrap_or_default();
    to_jstring(&mut env, s)
}

/// Загрузка моделей с диска (потоковое чтение .tzf). Возвращает указатель или 0.
#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeLoad(
    mut env: JNIEnv,
    _c: JClass,
    asr: JString,
    vad: JString,
) -> jlong {
    let (asr_s, vad_s) = match (get_string(&mut env, &asr), get_string(&mut env, &vad)) {
        (Some(a), Some(v)) => (a, v),
        _ => {
            set_err("bad model path");
            return 0;
        }
    };
    match tinyasr::Models::load_file(&asr_s, &vad_s) {
        Ok(models) => Box::into_raw(Box::new(ModelsBox { models })) as jlong,
        Err(e) => {
            set_err(e);
            0
        }
    }
}

#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeFree(
    _env: JNIEnv,
    _c: JClass,
    models: jlong,
) {
    if models != 0 {
        unsafe {
            drop(Box::from_raw(models as *mut ModelsBox));
        }
    }
}

/// Новая сессия распознавания: lang — ровно один код языка модели ("ru", "en", "uk").
#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeSessionNew(
    mut env: JNIEnv,
    _c: JClass,
    models: jlong,
    lang: JString,
) -> jlong {
    if models == 0 {
        set_err("models not loaded");
        return 0;
    }
    let lang = match get_string(&mut env, &lang) {
        Some(s) => s,
        None => {
            set_err("bad language");
            return 0;
        }
    };
    let mb = unsafe { &*(models as *const ModelsBox) };
    let mptr: *const tinyasr::Models = &mb.models;
    match tinyasr::Session::new(unsafe { &*mptr }, &lang, tinyasr::Options::default()) {
        Ok(s) => {
            let s: tinyasr::Session<'static> = unsafe { std::mem::transmute(s) };
            Box::into_raw(Box::new(SessionBox {
                _models: mptr,
                session: s,
            })) as jlong
        }
        Err(e) => {
            set_err(&e);
            0
        }
    }
}

/// Порция звука: 16 кГц моно float [-1, 1]. Возвращает JSON-массив событий.
#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeSessionPush(
    mut env: JNIEnv,
    _c: JClass,
    session: jlong,
    pcm: JFloatArray,
    len: jint,
) -> jstring {
    if session == 0 || len <= 0 {
        return to_jstring(&mut env, "[]".to_string());
    }
    let n = len as usize;
    let mut buf = vec![0f32; n];
    if env.get_float_array_region(&pcm, 0, &mut buf).is_err() {
        set_err("bad pcm array");
        return to_jstring(&mut env, "[]".to_string());
    }
    let sb = unsafe { &mut *(session as *mut SessionBox) };
    let ev = sb.session.push(&buf);
    events_jstring(&mut env, &ev)
}

/// Конец записи: дожидаемся финального разбора. Возвращает JSON-массив событий.
#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeSessionFinish(
    mut env: JNIEnv,
    _c: JClass,
    session: jlong,
) -> jstring {
    if session == 0 {
        return to_jstring(&mut env, "[]".to_string());
    }
    let sb = unsafe { &mut *(session as *mut SessionBox) };
    let ev = sb.session.finish();
    events_jstring(&mut env, &ev)
}

#[no_mangle]
pub extern "system" fn Java_com_plannertate_phone_TinyAsr_nativeSessionFree(
    _env: JNIEnv,
    _c: JClass,
    session: jlong,
) {
    if session != 0 {
        unsafe {
            drop(Box::from_raw(session as *mut SessionBox));
        }
    }
}
