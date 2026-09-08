terraform {
  required_version = ">= 1.6.0"

  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
    tls = {
      source  = "hashicorp/tls"
      version = "~> 4.0"
    }
  }

  # Remote state is recommended once this is real infrastructure someone
  # else might also apply against (e.g. an S3 backend + DynamoDB lock
  # table). Left as local state for now since this hasn't been deployed
  # yet -- switch to a backend block before a second person touches this.
  # backend "s3" {
  #   bucket         = "CHANGE-ME-tfstate-bucket"
  #   key            = "deeptech-outreach/terraform.tfstate"
  #   region         = "us-east-1"
  #   dynamodb_table = "CHANGE-ME-tf-locks"
  #   encrypt        = true
  # }
}

provider "aws" {
  region = var.aws_region

  default_tags {
    tags = {
      Project     = "deeptech-outreach"
      Environment = var.environment
      ManagedBy   = "terraform"
    }
  }
}
