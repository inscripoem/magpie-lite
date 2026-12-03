use magpie_lite_gateway::providers::reconcile;
use serde_json::json;
use std::collections::HashSet;

#[test]
fn keeps_successful_lists_for_the_same_plugin_and_account() {
    let previous = vec![json!({
        "id":"vendor", "spec":"plugin-a", "models":[{"id":"full"}],
        "accounts":[{"key":"first"}, {"key":"second", "models":[{"id":"second-full"}]}]
    })];
    let mut current = vec![json!({
        "id":"vendor", "spec":"plugin-a", "models":[{"id":"default"}],
        "fellBack":true, "listError":"offline", "unknown":{"future":7},
        "accounts":[{"key":"first", "fellBack":true, "listError":"offline"},
                    {"key":"second", "fellBack":true, "listError":"offline", "models":[]}]
    })];
    reconcile(&mut current, &previous, &HashSet::new());
    assert_eq!(current[0]["models"], json!([{"id":"full"}]));
    assert_eq!(
        current[0]["accounts"][1]["models"],
        json!([{"id":"second-full"}])
    );
    assert!(current[0].get("fellBack").is_none());
    assert!(current[0]["accounts"][0].get("fellBack").is_none());
    assert!(current[0]["accounts"][1].get("listError").is_none());
    assert_eq!(current[0]["unknown"], json!({"future":7}));
}

#[test]
fn does_not_take_a_list_from_a_different_plugin_or_failed_previous_list() {
    let previous = vec![
        json!({"id":"same", "spec":"old", "models":[{"id":"old"}]}),
        json!({"id":"other", "spec":"current", "fellBack":true, "models":[{"id":"bad"}]}),
    ];
    let mut current = vec![
        json!({"id":"same", "spec":"current", "fellBack":true, "models":[{"id":"fallback"}]}),
        json!({"id":"other", "spec":"current", "fellBack":true, "models":[{"id":"fallback"}]}),
    ];
    let original = current.clone();
    reconcile(&mut current, &previous, &HashSet::new());
    assert_eq!(current, original);
}

#[test]
fn keeps_only_unloaded_installed_plugins_without_a_replacement_provider() {
    let previous = vec![
        json!({"id":"keep", "spec":"installed", "unknown":"preserved"}),
        json!({"id":"removed", "spec":"removed"}),
        json!({"id":"replaced", "spec":"old"}),
    ];
    let mut current = vec![json!({"id":"replaced", "spec":"new"})];
    let installed = ["installed".to_owned(), "old".to_owned()]
        .into_iter()
        .collect();
    reconcile(&mut current, &previous, &installed);
    assert_eq!(
        current,
        vec![
            json!({"id":"replaced", "spec":"new"}),
            json!({"id":"keep", "spec":"installed", "unknown":"preserved"})
        ]
    );
}
