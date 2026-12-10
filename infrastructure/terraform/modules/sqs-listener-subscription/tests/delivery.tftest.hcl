mock_provider "aws" {}

variables {
  feature_environment = "demo"
  service_name        = "notes"
  listener_name       = "summarize_note"
  subscriptions = [
    {
      event_name          = "NoteCreated"
      source_service_name = "notes"
      topic_name          = "domain_events"
    },
  ]
  topic_arns = {
    domain_events = "arn:aws:sns:us-east-1:000000000000:demodomain-events"
  }
}

run "listeners_receive_the_sns_envelope_their_parser_reads" {
  command = plan

  assert {
    condition     = alltrue([for subscription in aws_sns_topic_subscription.listener : subscription.raw_message_delivery == false])
    error_message = "SnsMessageParser reads the SNS envelope (MessageId, Message, Timestamp, MessageAttributes); raw message delivery would hand the listener a bare body."
  }

  assert {
    condition     = alltrue([for subscription in aws_sns_topic_subscription.listener : subscription.filter_policy_scope == "MessageAttributes"])
    error_message = "Listener filter policies match the published message attributes."
  }
}
