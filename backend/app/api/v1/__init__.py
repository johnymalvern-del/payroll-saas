from fastapi import APIRouter

from app.api.v1.audit_log import router as audit_log_router
from app.api.v1.auth.me import router as auth_me_router
from app.api.v1.auth.router import router as auth_router
from app.api.v1.branches import router as branches_router
from app.api.v1.company.router import router as company_router
from app.api.v1.departments import router as departments_router
from app.api.v1.devices import router as devices_router
from app.api.v1.employee_work_patterns import router as employee_work_patterns_router
from app.api.v1.employees import router as employees_router
from app.api.v1.import_employees import router as import_employees_router
from app.api.v1.pay_history import router as pay_history_router
from app.api.v1.payroll_change_requests import router as payroll_change_requests_router
from app.api.v1.payroll_employee_fields import router as payroll_employee_fields_router
from app.api.v1.payroll_employees import router as payroll_employees_router
from app.api.v1.payroll_formulas import router as payroll_formulas_router
from app.api.v1.payroll_pay_periods import router as payroll_pay_periods_router
from app.api.v1.payroll_payslips import router as payroll_payslips_router
from app.api.v1.payroll_reports import router as payroll_reports_router
from app.api.v1.payroll_salary_assignments import (
    employee_history_router as payroll_salary_assignments_history_router,
)
from app.api.v1.payroll_salary_assignments import (
    router as payroll_salary_assignments_router,
)
from app.api.v1.payroll_salary_structures import router as payroll_salary_structures_router
from app.api.v1.payroll_settings import router as payroll_settings_router
from app.api.v1.statutory import router as statutory_router
from app.api.v1.payroll_system_types import router as payroll_system_types_router
from app.api.v1.payroll_types import router as payroll_types_router
from app.api.v1.positions import router as positions_router
from app.api.v1.public_holidays import router as public_holidays_router
from app.api.v1.punches import router as punches_router
from app.api.v1.register import router as register_router
from app.api.v1.shift_rate_rules import router as shift_rate_rules_router
from app.api.v1.shifts import router as shifts_router
from app.api.v1.sites import router as sites_router
from app.api.v1.users import router as users_router
from app.api.v1.work_patterns import router as work_patterns_router

from app.api.v1.attendance import router as attendance_router
from app.api.v1.exceptions import router as exceptions_router
from app.api.v1.adjustments import router as adjustments_router
from app.api.v1.sheet import router as sheet_router
from app.api.v1.reason_codes import router as reason_codes_router
from app.api.v1.leave_types import router as leave_types_router
from app.api.v1.leave_balances import router as leave_balances_router
from app.api.v1.leave_accruals import router as leave_accruals_router
from app.api.v1.leave_requests import router as leave_requests_router
from app.api.v1.intelligence_settings import router as intelligence_settings_router
from app.api.v1.intelligence_decisions import router as intelligence_decisions_router

# Biometric attendance programme. These two modules are kept out of the
# alphabetised block above so that everything belonging to the programme is
# visible in one place: consent capture, the (gated) enrolment refusal, and the
# non-biometric PIN fallback required by section 4 of the privacy policy.
from app.api.v1.biometric_consent import router as biometric_consent_router
from app.api.v1.employee_pin import router as employee_pin_router

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(register_router)
api_router.include_router(auth_router)
api_router.include_router(auth_me_router)
api_router.include_router(company_router)
api_router.include_router(branches_router)
api_router.include_router(sites_router)
api_router.include_router(departments_router)
api_router.include_router(positions_router)
api_router.include_router(import_employees_router)
api_router.include_router(employees_router)
api_router.include_router(pay_history_router)
api_router.include_router(users_router)
api_router.include_router(audit_log_router)
api_router.include_router(shifts_router)
api_router.include_router(shift_rate_rules_router)
api_router.include_router(work_patterns_router)
api_router.include_router(employee_work_patterns_router)
api_router.include_router(public_holidays_router)
api_router.include_router(devices_router)
api_router.include_router(punches_router)
api_router.include_router(attendance_router)
api_router.include_router(exceptions_router)
api_router.include_router(adjustments_router)
api_router.include_router(sheet_router)
api_router.include_router(reason_codes_router)
api_router.include_router(leave_types_router)
api_router.include_router(leave_balances_router)
api_router.include_router(leave_accruals_router)
api_router.include_router(leave_requests_router)
api_router.include_router(intelligence_settings_router)
api_router.include_router(intelligence_decisions_router)
api_router.include_router(payroll_settings_router)
api_router.include_router(statutory_router)
api_router.include_router(payroll_types_router)
api_router.include_router(payroll_employees_router)
api_router.include_router(payroll_formulas_router)
api_router.include_router(payroll_change_requests_router)
api_router.include_router(payroll_employee_fields_router)
api_router.include_router(payroll_system_types_router)
api_router.include_router(payroll_pay_periods_router)
api_router.include_router(payroll_payslips_router)
api_router.include_router(payroll_reports_router)
api_router.include_router(payroll_salary_structures_router)
api_router.include_router(payroll_salary_assignments_router)
api_router.include_router(payroll_salary_assignments_history_router)

# Biometric attendance programme (see the import comment above).
api_router.include_router(biometric_consent_router)
api_router.include_router(employee_pin_router)

# END OF FILE