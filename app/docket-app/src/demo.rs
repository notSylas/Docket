//! Explicit in-memory fixtures. This module never starts a daemon or opens a library.
use docket_proto::api::{AskResult, Citation, SourceInfo};
use serde_json::json;

pub const QUESTION: &str = "What notice is required to terminate the Northstar agreement?";
pub const ANSWER: &str = "The sample agreement requires 30 days’ written notice before termination. [SIM-01]\n\nThe sample amendment leaves the notice period unchanged and updates the delivery address. [SIM-02]";

pub fn answer() -> AskResult {
    AskResult { answer: ANSWER.into(), citations: vec![
        Citation { label: "[SIM-01]".into(), source_display_name: "Northstar · Services agreement".into(), chunk_id: "simulated-01".into(), excerpt: "12.2 Termination on notice\n\nEither party may terminate this Agreement by giving the other party not less than thirty (30) days’ written notice. Notice must be delivered to the address specified in Schedule 1.".into() },
        Citation { label: "[SIM-02]".into(), source_display_name: "Northstar · Amendment 01".into(), chunk_id: "simulated-02".into(), excerpt: "3. Notices\n\nThe address for delivery of notices is replaced by the address in Annex A. All other provisions, including the notice period in clause 12.2, remain unchanged.".into() },
    ], ..Default::default() }
}

/// A scripted sample never widens the selected demo source. Other scopes
/// get an explicit simulated abstention rather than unrelated sample cites.
pub fn answer_for(scope: Option<&str>) -> AskResult {
    if scope.is_none() || scope == Some("demo-contracts") {
        answer()
    } else {
        AskResult { abstained: true, answer: "The simulated fixture has no answer in this source. Choose Commercial agreements to inspect the sample passages.".into(), ..Default::default() }
    }
}

pub fn sources() -> Vec<SourceInfo> {
    serde_json::from_value(json!([
        {"id":"demo-contracts","display_name":"Commercial agreements","path":"Simulated folder · no files accessed","status":"active","files":24,"readiness":"ready","counts":{"snapshot_ms":0,"versions":{"known":true,"unit":"current_version_per_file","total":24,"ready":24,"keyword_only":0,"empty_ready":0,"pending":0,"failed":0,"other":0,"reconciles":true},"job":{"known":true,"unit":"ingestion_file_result_of_one_job","status":"succeeded","files":26,"outcomes":{"ingested":24,"skipped":2},"skipped_by_code":{"unsupported_format":2},"reconciles":true}}},
        {"id":"demo-policy","display_name":"Operations & policy","path":"Simulated folder · no files accessed","status":"active","files":14,"readiness":"partial","anomalies":["empty_ready"],"counts":{"snapshot_ms":0,"versions":{"known":true,"unit":"current_version_per_file","total":18,"ready":10,"keyword_only":4,"empty_ready":1,"pending":2,"failed":1,"other":0,"reconciles":true},"queue":{"known":true,"unit":"ingest_queue_row","queued":2,"running":0,"dead":1},"job":{"known":true,"unit":"ingestion_file_result_of_one_job","status":"partial","files":21,"outcomes":{"ingested":17,"failed":1,"skipped":3},"skipped_by_code":{"unsupported_format":3},"failed_by_code":{"parse_failed":1},"reconciles":true}}},
        {"id":"demo-research","display_name":"Research notes","path":"Simulated folder · no files accessed","status":"active","files":0,"readiness":"indexing","counts":{"versions":{"known":true,"unit":"current_version_per_file","total":6,"ready":0,"keyword_only":0,"empty_ready":0,"pending":6,"failed":0,"other":0,"reconciles":true},"job":{"known":false,"reason":"no_whole_source_job"}}},
        {"id":"demo-unreviewed","display_name":"Imported references","path":"Simulated folder · no files accessed","status":"active","files":0,"readiness":"unknown","counts":{"versions":{"known":false,"reason":"snapshot_unavailable"},"job":{"known":false,"reason":"no_whole_source_job"}}},
        {"id":"demo-failed","display_name":"Scanned correspondence","path":"Simulated folder · no files accessed","status":"active","files":0,"readiness":"failed","counts":{"versions":{"known":true,"unit":"current_version_per_file","total":3,"ready":0,"keyword_only":0,"empty_ready":0,"pending":0,"failed":3,"other":0,"reconciles":true},"job":{"known":true,"status":"failed","files":3,"outcomes":{"failed":3},"failed_by_code":{"parse_failed":3},"reconciles":true}}},
        {"id":"demo-empty","display_name":"Meeting attachments","path":"Simulated folder · no files accessed","status":"active","files":0,"readiness":"empty","counts":{"versions":{"known":true,"unit":"current_version_per_file","total":2,"ready":0,"keyword_only":0,"empty_ready":2,"pending":0,"failed":0,"other":0,"reconciles":true},"job":{"known":true,"status":"succeeded","files":2,"outcomes":{"ingested":2},"reconciles":true}}},
        {"id":"demo-archive","display_name":"Previous archive","path":"Simulated folder · no files accessed","status":"revoked","files":0,"readiness":"unavailable"}
    ])).expect("static demo sources must match the existing protocol")
}

pub fn metadata(chunk: &str) -> (&'static str, &'static str) {
    match chunk {
        "simulated-02" => ("Page 2 · Notices", "Sample version 1 · fictional"),
        _ => ("Page 12 · Termination", "Sample version 2 · fictional"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn fixtures_distinguish_unknown_from_known_zero_and_all_requested_readiness_states() {
        use docket_proto::status::Readiness;
        let sources = sources();
        for state in [
            Readiness::Ready,
            Readiness::Indexing,
            Readiness::Partial,
            Readiness::Unknown,
            Readiness::Failed,
            Readiness::Empty,
        ] {
            assert!(sources.iter().any(|s| s.readiness == Some(state)));
        }
        let unknown = sources.iter().find(|s| s.id == "demo-unreviewed").unwrap();
        let empty = sources.iter().find(|s| s.id == "demo-empty").unwrap();
        assert_eq!(
            crate::model::source_summary(unknown),
            "Usable count unknown"
        );
        assert_eq!(crate::model::source_summary(empty), "0 usable files");
    }

    #[test]
    fn demo_data_is_explicit_and_counts_do_not_merge_units() {
        let sources = sources();
        for s in &sources {
            assert!(s.path.contains("Simulated"));
        }
        let counts = sources[1].counts.as_ref().unwrap();
        let v = counts.versions.as_ref().unwrap();
        assert_eq!(
            v.total,
            Some(
                v.ready.unwrap()
                    + v.keyword_only.unwrap()
                    + v.pending.unwrap()
                    + v.failed.unwrap()
                    + v.empty_ready.unwrap()
            )
        );
        assert!(
            !sources[2]
                .counts
                .as_ref()
                .unwrap()
                .job
                .as_ref()
                .unwrap()
                .known
        );
        for c in answer().citations {
            assert!(c.label.starts_with("[SIM-"));
            assert!(c.chunk_id.starts_with("simulated-"));
        }
    }
}
