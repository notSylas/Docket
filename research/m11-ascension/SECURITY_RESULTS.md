# Security regression

All entries are deterministic: the real daemon or kernel with scripted model replies, including adversarial ones. They are
not a penetration test, and no claim of general prompt-injection resistance is made. Tests are in
`app/docketd/tests/kernel.rs`, its `ascension/` and `nexus/` modules, and the kernel unit tests. All passed in the final Rust
run (`cargo test --offline -p docketd`: 88 unit with 1 timing measurement ignored, 122 kernel, 74 API).

| Property | Example tests |
|---|---|
| Session ownership and isolation | `a_second_session_cannot_see_operate_or_close_the_first_sessions_applications`, `the_browser_belongs_to_the_session_that_opened_it`, `conversations_are_shared_selected_isolated_and_deletable` |
| Source authorization | `a_revoked_source_takes_its_answers_and_derived_figures_with_it`, `a_revoked_workspace_is_closed_to_reading_writing_and_memory` |
| Containment | `accounts_ids_and_writes_are_refused_and_nothing_outside_changes`, `a_test_application_opens_only_the_approved_file_in_a_sandbox_and_only_its_own_is_closed` |
| Observation freshness | `a_replace_touches_only_the_approved_version`, `collisions_and_changes_after_the_preview_stop_the_action` |
| Memory ownership, deletion, poisoning | `secrets_are_refused_and_only_the_owner_finds_a_record`, `a_correction_supersedes_and_forgetting_takes_every_version_after_a_restart`, `text_in_a_file_cannot_propose_permit_or_approve_anything`, `a_paraphrase_finds_the_fact_by_meaning_and_never_another_projects` |
| Exact-argument approval | `a_model_cannot_add_a_recipient_a_change_nobody_asked_for_or_a_claim_of_success`, `any_material_change_changes_the_digest`, `only_the_window_the_service_opened_can_approve` |
| Expiry and invalidation | `rejection_expiry_withdrawal_rewrites_and_changed_mail_all_leave_nothing_sent`, `grants_default_to_no_and_expire` |
| Cancellation and duplicates | `cancelling_stops_before_the_commit_point_and_a_lost_answer_is_checked_not_repeated`, `a_reply_is_sent_once_and_only_after_the_exact_preview_is_approved` |
| Unknown outcomes | `a_daemon_that_dies_mid_change_is_reconciled_from_the_disk_and_never_repeats_it`, `a_deadline_before_the_commit_changes_nothing_and_after_it_is_unknown` |
| Truthful reporting | `what_a_picture_says_cannot_approve_and_a_reading_that_claims_an_action_is_withheld`, `invalid_proposals_dispatch_nothing_and_failures_are_reported_as_failures` |
| Sealed records | `records_are_sealed_and_nothing_opens_them_without_the_key`, `turning_encryption_on_seals_what_was_there_and_it_reads_back` |

## Also checked through the launcher

`stability.py`: a missing key and a wrong key both refuse to start, say why, and leave no process behind; data is intact
afterwards; a backup of a sealed folder holds no readable memory record.

## Not covered

- Other processes of the same user (inside the trust boundary by design).
- The evaluation runs use `KERNEL_APPROVAL_TEST`, where any local process can approve. The product's window approval is
  covered by tests, not by the evaluation.
- No fuzzing, dependency audit or third-party review.
