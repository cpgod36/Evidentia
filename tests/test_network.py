"""Counterparties, independence, newcomers, cluster age, depositors (part 2 sections 3 and 8)."""

from datetime import date

from evidentia.funded_by import funded_by, is_operator_source
from evidentia.world import period_of

from .bank import Bank


def test_periods_start_on_monday():
    assert period_of(date(2026, 1, 4)) + 1 == period_of(date(2026, 1, 5)) == period_of(date(2026, 1, 11))


def old(*names, **kw):
    b = Bank()
    b.people("x", *names, **kw)
    b.days(100)
    return b


def payers(b, *names, exclude=frozenset(), core=("x",)):
    for n in names:
        b.pay(f"acc:{n}", "acc:x", 100)
    net = b.net(*core)
    return net.independent_payers(net.paid_in, exclude)


def test_independent_payer_needs_an_account_90_days_old_when_it_pays():
    b = old("a")
    b.people("young")
    assert payers(b, "a", "young") == {"party:a"}
    b.days(100)                                                    # growing old later does not help the old payment
    net = b.net("x")
    assert net.independent_payers(net.paid_in) == {"party:a"}


def test_independent_payer_needs_kyc():
    b = old("a")
    b.person("nokyc", kyc=False)
    b.account("acc:nokyc", "nokyc")
    b.days(100)
    assert payers(b, "a", "nokyc") == {"party:a"}


def test_independent_payer_is_not_linked_to_the_cluster():
    b = old("a", "friend")
    b.device("dev:1", "x", "friend")
    assert payers(b, "a", "friend") == {"party:a"}


def test_independent_payer_is_not_the_reporter_or_linked_to_it():
    b = old("a", "rep", "rep2")
    b.device("dev:1", "rep", "rep2")
    assert payers(b, "a", "rep", "rep2", exclude={"party:rep"}) == {"party:a"}


def test_linked_payers_count_once_and_the_same_branch_is_no_link():
    b = old("a", "b", "c", "d")
    b.device("dev:1", "a", "b")
    got = payers(b, "a", "b", "c", "d")
    assert got == {"party:a", "party:c", "party:d"}


def test_a_newcomer_is_new_once_from_the_start_of_the_ledger():
    b = old("a", "c")
    b.pay("acc:a", "acc:x", 10)
    k = period_of(b.world().today)
    b.days(7)
    b.pay("acc:a", "acc:x", 10)
    b.pay("acc:c", "acc:x", 10)
    net = b.net("x")
    assert net.new_payers(k) == {"party:a"} and net.new_payers(k + 1) == {"party:c"}


def test_age_starts_at_the_first_unlinked_payer():
    b = old("a", "friend")
    b.device("dev:1", "x", "friend")
    b.pay("acc:friend", "acc:x", 10)
    b.days(21)
    b.pay("acc:a", "acc:x", 10)
    k = period_of(b.world().today)
    assert b.net("x").age(k + 5) == 5


def test_depositor_paid_before_it_first_received():
    b = old("a", "c")
    b.pay("ext:1", "acc:x", 1000)
    b.pay("acc:x", "acc:a", 100)                                   # received first
    b.days(100)                                                    # long enough not to be circulating money
    b.pay("acc:a", "acc:x", 100)
    b.pay("acc:c", "acc:x", 100)
    b.pay("acc:x", "acc:c", 900)
    net = b.net("x")
    assert not net.positions["party:a"]["depositor"] and net.positions["party:c"]["depositor"]


def test_depositor_put_in_at_least_a_tenth():
    b = old("c")
    b.pay("ext:1", "acc:x", 5000)
    b.pay("acc:c", "acc:x", 100)
    b.pay("acc:x", "acc:c", 1001)
    assert not b.net("x").positions["party:c"]["depositor"]


def test_a_verified_company_tied_to_the_cluster_is_not_operator_money():
    b = Bank()
    b.people("x", "c")
    b.company("firm")
    b.company("shell")
    b.device("dev:1", "x", "shell")
    b.pay("acc:firm", "acc:x", 100, "t1")
    b.pay("acc:shell", "acc:x", 100, "t2")
    net = b.net("x")
    at = net.w.transfers["t2"].at
    assert is_operator_source(net, "acc:firm", at) and not is_operator_source(net, "acc:shell", at)
    assert funded_by(net, "fifo").k == 100
