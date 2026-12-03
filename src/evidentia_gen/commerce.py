"""Tham số sinh hoạt tổ chức; số lượng tổ chức vẫn đọc từ đặc tả qua population.py."""

from dataclasses import dataclass, fields
from importlib.resources import files

import yaml


@dataclass(frozen=True)
class CommercePolicy:
    version: int
    shop_mcc: str
    startup_mcc: str
    shop_activity: str
    startup_activity: str
    shop_channel: str
    startup_channel: str
    volume_min: int
    volume_max: int
    volume_step: int
    revenue_period_weeks: int
    shopping_numerator: int
    shopping_denominator: int
    supplier_numerator: int
    supplier_denominator: int
    payroll_numerator: int
    payroll_denominator: int
    payout_delay_seconds: int
    verifier_count: int
    external_client_count: int
    supplier_count: int

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.type is int and (type(value) is not int or value <= 0):
                raise ValueError(f"{field.name} must be a positive integer")
            if field.type is str and (not isinstance(value, str) or not value):
                raise ValueError(f"{field.name} must be a non-empty string")
        if self.version != 1 or self.volume_max < self.volume_min:
            raise ValueError("unsupported commerce version or invalid volume range")
        if (self.volume_min + self.volume_step - 1) // self.volume_step > self.volume_max // self.volume_step:
            raise ValueError("volume range must contain a multiple of volume_step")
        for numerator, denominator in ((self.shopping_numerator, self.shopping_denominator),
                                        (self.supplier_numerator, self.supplier_denominator),
                                        (self.payroll_numerator, self.payroll_denominator)):
            if numerator >= denominator:
                raise ValueError("commerce shares must be strictly between zero and one")
        if self.supplier_numerator * self.payroll_denominator + self.payroll_numerator * self.supplier_denominator >= (
            self.supplier_denominator * self.payroll_denominator
        ):
            raise ValueError("supplier and payroll shares must leave a positive reserve")


def load_commerce_policy() -> CommercePolicy:
    return CommercePolicy(**yaml.safe_load(files(__package__).joinpath("commerce.yaml").read_text(encoding="utf-8")))
