"""Amazon RDS for PostgreSQL as a database provider: one encrypted instance, public or private, per app and scope, reached with the role of the organization's own databases connection."""

from apx_aws.rds.provider import RdsProvider

__all__ = ["RdsProvider"]
