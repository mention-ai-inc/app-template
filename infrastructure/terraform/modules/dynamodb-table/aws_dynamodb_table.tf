resource "aws_dynamodb_table" "table" {
  name                        = var.table_name
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  stream_enabled              = true
  stream_view_type            = "NEW_AND_OLD_IMAGES"
  deletion_protection_enabled = var.is_production

  attribute {
    name = "pk"
    type = "S"
  }

  attribute {
    name = "sk"
    type = "S"
  }

  attribute {
    name = "_collection"
    type = "S"
  }

  attribute {
    name = "_document_id"
    type = "S"
  }

  global_secondary_index {
    name            = "gsi1"
    hash_key        = "_collection"
    range_key       = "_document_id"
    projection_type = "ALL"
  }

  ttl {
    attribute_name = "ttl"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = var.is_production
  }

  server_side_encryption {
    enabled = true
  }
}
