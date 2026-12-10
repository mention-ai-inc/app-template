variable "services" {
  type        = any
  description = "The services map of the services configuration."

  validation {
    condition = can(keys(var.services)) && alltrue([
      for service in values(var.services) : can(keys(service)) && length(setsubtract(keys(service), [
        "servers", "executor_pools", "executors", "listeners", "listener_pool", "jobs", "triggers", "trigger_pool",
      ])) == 0
    ])
    error_message = "Each service is a map whose keys are among servers, executor_pools, executors, listeners, listener_pool, jobs, triggers and trigger_pool."
  }

  validation {
    condition = can(keys(var.services)) && alltrue([
      for service in values(var.services) : alltrue([
        for executor in values(try(service.executors, {})) : contains(keys(try(service.executor_pools, {})), try(executor.pool, ""))
      ])
    ])
    error_message = "Each service's executor names, in pool, one of that service's executor_pools."
  }

  validation {
    condition = can(keys(var.services)) && alltrue([
      for service in values(var.services) : alltrue([
        for listener in values(try(service.listeners, {})) : try(length(listener.subscriptions) > 0, false) && alltrue([
          for subscription in try(listener.subscriptions, []) : alltrue([
            for field in ["event_name", "source_service_name", "topic_name"] : try(subscription[field] != "", false)
          ]) && contains([for topic in values(var.topics) : topic.name], try(subscription.topic_name, ""))
        ])
      ])
    ])
    error_message = "Each service's listener has subscriptions, each naming an event_name, a source_service_name and the name of one of the topics."
  }

  validation {
    condition = can(keys(var.services)) && alltrue([
      for service in values(var.services) : alltrue([
        for trigger in values(try(service.triggers, {})) : try(trigger.collection != "", false)
      ])
    ])
    error_message = "Each service's trigger names its collection."
  }
}

variable "apps" {
  type        = any
  description = "The apps map of the services configuration."

  validation {
    condition = can(keys(var.apps)) && alltrue([
      for app in values(var.apps) : can(keys(app)) && length(setsubtract(keys(app), [
        "servers", "executor_pools", "executors", "listeners", "listener_pool", "jobs",
      ])) == 0
    ])
    error_message = "Each app is a map whose keys are among servers, executor_pools, executors, listeners, listener_pool and jobs: an app has no triggers."
  }

  validation {
    condition = can(keys(var.apps)) && alltrue([
      for app in values(var.apps) : alltrue([
        for executor in values(try(app.executors, {})) : contains(keys(try(app.executor_pools, {})), try(executor.pool, ""))
      ])
    ])
    error_message = "Each app's executor names, in pool, one of that app's executor_pools."
  }

  validation {
    condition = can(keys(var.apps)) && alltrue([
      for app in values(var.apps) : alltrue([
        for listener in values(try(app.listeners, {})) : try(length(listener.subscriptions) > 0, false) && alltrue([
          for subscription in try(listener.subscriptions, []) : alltrue([
            for field in ["event_name", "source_service_name", "topic_name"] : try(subscription[field] != "", false)
          ]) && contains([for topic in values(var.topics) : topic.name], try(subscription.topic_name, ""))
        ])
      ])
    ])
    error_message = "Each app's listener has subscriptions, each naming an event_name, a source_service_name and the name of one of the topics."
  }

  validation {
    condition     = can(keys(var.apps)) && can(keys(var.services)) && length(setintersection(keys(var.services), keys(var.apps))) == 0
    error_message = "A name is either a service or an app, not both."
  }
}

variable "topics" {
  type        = map(map(string))
  description = "The topics map of the services configuration."
}
