moved {
  from = module.cloud-run-service-executor
  to   = module.cloud-tasks-queue
}

moved {
  from = module.cloud-run-service-listener
  to   = module.pubsub-listener-subscription
}

moved {
  from = module.cloud-run-service-trigger
  to   = module.eventarc-trigger
}

moved {
  from = google_firestore_field.event-ttl["notes"]
  to   = google_firestore_field.ttl["notes_events"]
}

moved {
  from = google_firestore_field.command-ttl["notes"]
  to   = google_firestore_field.ttl["notes_commands"]
}

moved {
  from = google_firestore_field.audit-ttl["notes"]
  to   = google_firestore_field.ttl["notes_audit"]
}
