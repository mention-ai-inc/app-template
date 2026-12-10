variable "services" {
  type = any
}

variable "apps" {
  type = any
}

variable "topics" {
  type = map(map(string))
}

run "the_committed_declarations_are_well_formed" {
  command = plan

  module {
    source = "../../modules/deployables"
  }

  variables {
    services = var.services
    apps     = var.apps
    topics   = var.topics
  }
}
