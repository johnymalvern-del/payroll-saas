"""Tenant model exports.

Imports every tenant model module so one `import app.db.tenant.models`
registers all tables with the SQLAlchemy mapper.

This is load-bearing. employee_deduction has a foreign key to
employee_salary_structure_assignment. A process that imports only
models.pay raises NoReferencedTableError on its first flush, and the message
names a table rather than the import that was missed -- it reads like a
broken schema.

The running application never hit this because routers import services, which
import the specific modules a request needs. A worker, a management command
or a script that touches models directly has no such chain and must import
this package first.

Note: importing any submodule executes this file, so an error here breaks
every import of every model, including tests.
"""
from __future__ import annotations

from app.db.tenant.models.devices import Device
from app.db.tenant.models.organisation import Branch, Company, Department, Site
from app.db.tenant.models.people import (
    BiometricConsent,
    BiometricEnrolment,
    Employee,
    EmployeePayHistory,
    User,
    UserScope,
)
from app.db.tenant.models.platform import AuditLog, Notification, Setting

from app.db.tenant.models.pay import (
    EarningType,
    DeductionType,
    EmployeeEarning,
    EmployeeDeduction,
    PayPeriod,
    PeriodReopenLog,
    PeriodAdjustment,
    PayrollRun,
    Payslip,
    PayslipLine,
    AdvanceRepayment,
)

from app.db.tenant.models.payroll_settings import (
    PayrollSettings,
)

from app.db.tenant.models.salary_structure import (
    SalaryStructure,
    SalaryStructureComponent,
    EmployeeSalaryStructureAssignment,
    EmployeeSalaryStructureAssignmentAttempt,
)

__all__ = [
    "AdvanceRepayment",
    "AuditLog",
    "BiometricConsent",
    "BiometricEnrolment",
    "Branch",
    "Company",
    "DeductionType",
    "Department",
    "Device",
    "EarningType",
    "Employee",
    "EmployeeDeduction",
    "EmployeeEarning",
    "EmployeePayHistory",
    "EmployeeSalaryStructureAssignment",
    "EmployeeSalaryStructureAssignmentAttempt",
    "Notification",
    "PayPeriod",
    "PayrollRun",
    "PayrollSettings",
    "Payslip",
    "PayslipLine",
    "PeriodAdjustment",
    "PeriodReopenLog",
    "SalaryStructure",
    "SalaryStructureComponent",
    "Setting",
    "Site",
    "User",
    "UserScope",
]
