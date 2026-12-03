#!/usr/bin/env python3
"""Opt-in listing projection on the exact installed-provider catalog experiment."""
import argparse
from hashlib import sha256
import json
from pathlib import Path


CATALOG_SOURCE = "83290770852d29c2d62e0291b73b34b248b88999598c550d95454cfabff8ea57"
EDITS = (
    ('use crate::{array, documents,', '#[path = "model_metadata.rs"]\nmod metadata;\n\nuse crate::{array, documents,'),
    ('''    pub name: String,
}

pub struct Account''', '''    pub name: String,
    metadata: metadata::View,
}

impl Model {
    pub fn public_row(&self, provider: &Provider) -> String {
        self.metadata.render(&self.public_id, &provider.id, &self.name, &provider.name)
    }
}

pub struct Account'''),
    ("    pub hint: String,\n    pub account_id: String,\n", ""),
    ("    pub api: String,\n", ""),
    ('''        let models = array(field(provider, c"models")?)?.into_iter().map(|row| {''',
     '''        let raw_models = field(provider, c"models")?;
        let models = array(raw_models)?.into_iter().map(|row| {'''),
    ('''                       npm: npm.to_owned(), url: url.to_owned(), name: row.text(c"name").unwrap_or(model).to_owned() })''',
     '''                       npm: npm.to_owned(), url: url.to_owned(), metadata: metadata::View::from_bun(row, npm)?,
                       name: row.text(c"name").filter(|s| !s.is_empty()).unwrap_or(model).to_owned() })'''),
    ('''            Ok(Account { slot: slot.to_owned(), hint: row.text(c"hint").unwrap_or_default().to_owned(),
                         account_id: row.text(c"accountId").unwrap_or_default().to_owned(), models })''',
     '''            Ok(Account { slot: slot.to_owned(), models })'''),
    ('''name: name.to_owned(), api: api.to_owned(), models, accounts''',
     '''name: name.to_owned(), models, accounts'''),
    ('''        let rows: Vec<_> = self.providers.iter().flat_map(|provider| provider.models.iter().map(|model| {
            format!(r#"{{"id":{},"object":"model","owned_by":{}}}"#, quote(&model.public_id), quote(&provider.id))
        })).collect();''',
     '''        let rows: Vec<_> = self.providers.iter().flat_map(|provider| {
            provider.models.iter().map(move |model| model.public_row(provider))
        }).collect();'''),
)
CAPTURE = ('''        Ok(Self { providers: vec![Provider''',
           '''        if env::var("MAGPIE_LITE_RUST_CAPTURE_MODEL_ROWS").as_deref() == Ok("1") {
            // Models only. The original result also holds account data.
            eprintln!("fixture-provider-models {}", raw_models.compact()?);
        }
        Ok(Self { providers: vec![Provider''')


def checked(path, digest):
    body = path.read_bytes()
    if sha256(body).hexdigest() != digest:
        raise ValueError(f"pinned input changed: {path}")
    return body


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog_source", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--capture-model-rows", action="store_true",
                        help="generate a scratch build with an optional model-only diagnostic")
    args = parser.parse_args()
    manifest = json.loads(checked(args.catalog_source / "source-hashes.json", CATALOG_SOURCE))
    files = {name: checked(args.catalog_source / name, digest) for name, digest in manifest["generated"].items()}
    providers = files["providers.rs"].decode("utf-8")
    edits = (*EDITS, CAPTURE) if args.capture_model_rows else EDITS
    for before, after in edits:
        if providers.count(before) != 1:
            raise ValueError(f"expected unique model metadata anchor {before!r}")
        providers = providers.replace(before, after)
    files["providers.rs"] = providers.encode("utf-8")
    files["model_metadata.rs"] = Path(__file__).with_name("model_metadata.rs").read_bytes()
    args.out.mkdir(parents=True, exist_ok=False)
    for name, data in files.items():
        (args.out / name).write_bytes(data)
    record = {"catalog_source_sha256": CATALOG_SOURCE, "capture_model_rows": args.capture_model_rows,
              "generated": {name: sha256(data).hexdigest() for name, data in files.items()}}
    (args.out / "source-hashes.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
