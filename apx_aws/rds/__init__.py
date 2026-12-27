"""Amazon RDS for PostgreSQL as a database provider: one private, encrypted instance per app and scope, reached with the role of the organization's own databases connection."""

from apx_aws.rds.provider import RdsProvider

__all__ = ["RdsProvider"]
