//! Projection of the pinned Bun fixture model rows onto b6's models API.
use crate::{array, invalid, json::{quote, Value}};
use std::ffi::CStr;
use std::io;

// catalog.Window in the pinned Go source. A smaller limit tells the list
// nothing. There are no maker/catalog overrides for these fixture models.
const LEAST_WINDOW: i64 = 2048;
const NATIVE: [&str; 3] = ["/v1/chat/completions", "/v1/responses", "/v1/messages"];

pub struct View {
    context: i64,
    output: i64,
    reasoning: bool,
    efforts: Vec<String>,
    inputs: Option<Vec<String>>,
    outputs: Option<Vec<String>>,
    native: Vec<&'static str>,
    free_price: bool,
}

impl View {
    pub fn from_bun(row: Value<'_>, npm: &str) -> io::Result<Self> {
        let input = window(count(row, c"input"));
        let context = window(count(row, c"context"));
        let context = match (input, context) {
            (0, declared) | (declared, 0) => declared,
            (input, context) => input.min(context),
        };
        let output = count(row, c"output");
        let output = if context > 0 { output.min(context) } else { output };

        let reasoning = yes(row, c"reasoning");
        let efforts = if reasoning { texts(row, c"variants")?.unwrap_or_default() } else { Vec::new() };
        let images = yes(row, c"image");
        let declared_inputs = if yes(row, c"inputsSaid") { texts(row, c"inputs")? } else { None };
        let inputs = match declared_inputs {
            Some(mut kinds) => {
                kinds.retain(|k| k != "image");
                if images {
                    let pos = usize::from(kinds.first().is_some_and(|k| k == "text"));
                    kinds.insert(pos, "image".to_owned());
                }
                Some(kinds)
            }
            None if images => Some(vec!["text".into(), "image".into()]),
            None if yes(row, c"imageSaid") => Some(vec!["text".into()]),
            None => None,
        };
        let outputs = texts(row, c"outputs")?;
        let also = texts(row, c"also")?.unwrap_or_default();
        let mut native = [false; NATIVE.len()];
        for name in std::iter::once(npm).chain(also.iter().map(String::as_str)) {
            let index = match name {
                "@ai-sdk/anthropic" | "@ai-sdk/google-vertex/anthropic" => Some(2),
                "@ai-sdk/openai" | "@ai-sdk/azure" => Some(1),
                // Code Assist, which Go omits from its three relay APIs.
                "@ai-sdk/google" => None,
                _ => Some(0),
            };
            if let Some(index) = index { native[index] = true; }
        }
        let native = NATIVE.into_iter().zip(native).filter_map(|(path, supported)| supported.then_some(path)).collect();
        let paid = row.get(c"cost").is_some_and(|cost| {
            [c"input", c"output"].into_iter().any(|key| cost.get(key).and_then(|v| v.compact().ok())
                .and_then(|text| text.parse::<f64>().ok()).is_some_and(|n| n > 0.0))
        });
        Ok(Self { context, output, reasoning, efforts, inputs, outputs, native,
                  free_price: yes(row, c"free") && !paid })
    }

    pub fn render(&self, public_id: &str, provider: &str, display_name: &str, provider_name: &str) -> String {
        // modelObject's fixed creation fields, rather than the host's own
        // model release dates. Fixture settings use the default label mode.
        let reasoning = self.reasoning || !self.efforts.is_empty();
        let mut fields = vec![
            format!(r#""id":{}"#, quote(public_id)), r#""object":"model""#.to_owned(),
            r#""type":"model""#.to_owned(), r#""created":0"#.to_owned(),
            r#""created_at":"2025-01-01T00:00:00Z""#.to_owned(),
            format!(r#""owned_by":{}"#, quote(provider)),
            format!(r#""display_name":{}"#, quote(display_name)),
            format!(r#""magpie_label":{}"#, quote(&format!("{display_name} · {provider_name}"))),
            format!(r#""reasoning":{reasoning}"#),
            format!(r#""reasoning_levels":{}"#, strings(&self.efforts)),
            format!(r#""supported_reasoning_levels":[{}]"#, self.efforts.iter()
                .map(|name| format!(r#"{{"effort":{}}}"#, quote(name))).collect::<Vec<_>>().join(",")),
            r#""tool_call":true"#.to_owned(),
            if reasoning { r#""supported_parameters":["tools","tool_choice","reasoning"]"# }
            else { r#""supported_parameters":["tools","tool_choice"]"# }.to_owned(),
        ];
        if self.context > 0 {
            for key in ["context_window", "context_length", "max_input_tokens"] {
                fields.push(format!(r#""{key}":{}"#, self.context));
            }
        }
        if self.output > 0 { fields.push(format!(r#""max_output_tokens":{}"#, self.output)); }
        if !self.native.is_empty() { fields.push(format!(r#""native_endpoints":{}"#, strings(&self.native))); }
        if self.inputs.is_some() || self.outputs.is_some() {
            let mut modalities = Vec::with_capacity(2);
            if let Some(input) = &self.inputs { modalities.push(format!(r#""input":{}"#, strings(input))); }
            if let Some(output) = &self.outputs { modalities.push(format!(r#""output":{}"#, strings(output))); }
            fields.push(format!(r#""modalities":{{{}}}"#, modalities.join(",")));
        }
        // The original policy prices an explicit plugin free model at zero.
        // Other prices can depend on maker catalogs or user settings.
        if self.free_price { fields.push(r#""pricing":{"completion":"0","prompt":"0"}"#.to_owned()); }
        format!("{{{}}}", fields.join(","))
    }
}

fn window(value: i64) -> i64 { if value >= LEAST_WINDOW { value } else { 0 } }

fn count(row: Value<'_>, key: &CStr) -> i64 { row.get(key).and_then(Value::number).unwrap_or(0) }

fn yes(row: Value<'_>, key: &CStr) -> bool { row.get(key).and_then(Value::boolean) == Some(true) }

fn texts(row: Value<'_>, key: &CStr) -> io::Result<Option<Vec<String>>> {
    row.get(key).map(|value| {
        array(value)?.into_iter().map(|item| item.string().map(str::to_owned)
            .ok_or_else(|| invalid("fixture model metadata expected text"))).collect()
    }).transpose()
}

fn strings(values: &[impl AsRef<str>]) -> String {
    format!("[{}]", values.iter().map(|s| quote(s.as_ref())).collect::<Vec<_>>().join(","))
}
