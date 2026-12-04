from ledger.matching.duplicates import find_duplicate_groups, score_duplicate
from ledger.matching.transfers import find_transfer_groups
from ledger.models import Direction, Platform
from tests.factories import make_txn


def test_duplicate_score_auto_merges_same_day_unique_card_match():
    bank = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:00:00",
    )
    channel = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T09:00:00",
    )
    assert score_duplicate(bank, channel) >= 8


def test_only_amount_and_date_does_not_auto_merge():
    bank = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:00:00",
    )
    channel = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="5678",
        occurred_at="2026-11-02T10:00:00",
    )
    assert score_duplicate(bank, channel) < 8


def test_channel_side_marker_with_conflicting_tail_does_not_auto_merge():
    bank = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:00:00",
    )
    channel = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="5678",
        counterparty="支付宝商户",
        occurred_at="2026-11-01T10:00:00",
    )
    assert score_duplicate(bank, channel) < 8


def test_wallet_topup_is_transfer():
    bank = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=50000,
        counterparty="支付宝支付科技有限公司",
    )
    wallet = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.INFLOW,
        amount_cents=50000,
        counterparty="充值",
    )
    groups = find_transfer_groups([bank, wallet])
    assert groups[0].kind == "transfer"


def test_one_bank_payment_can_match_two_channel_rows():
    bank = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:00:00",
    )
    a = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=6000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T09:00:00",
    )
    b = make_txn(
        id=3,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=4000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T09:01:00",
    )
    groups = find_duplicate_groups([bank, a, b])
    assert groups[0].kind == "duplicate"
    assert groups[0].auto is True


def test_amount_mismatch_goes_to_review():
    bank = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=9900,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:00:00",
    )
    channel = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T09:00:00",
    )
    groups = find_duplicate_groups([bank, channel])
    assert groups[0].auto is False


def test_generic_person_transfer_is_not_paired_automatically():
    outflow = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        counterparty="转账给同事",
    )
    inflow = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.INFLOW,
        amount_cents=10000,
        counterparty="报销",
    )
    assert find_transfer_groups([outflow, inflow]) == []


def test_investment_refund_is_single_side_transfer():
    refund = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.INFLOW,
        amount_cents=65000,
        counterparty="蚂蚁（杭州）基金销售有限公司",
        description="快捷退款",
        is_refund=True,
    )
    groups = find_transfer_groups([refund])
    assert groups[0].kind == "transfer"


def test_competing_bank_debits_are_not_auto_matched():
    bank_a = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:00:00",
    )
    bank_b = make_txn(
        id=2,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T10:01:00",
    )
    channel = make_txn(
        id=3,
        platform=Platform.ALIPAY,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        funding_account_tail="1234",
        occurred_at="2026-11-01T09:00:00",
    )
    groups = find_duplicate_groups([bank_a, bank_b, channel])
    assert groups
    assert all(group.auto is False for group in groups)


def test_wallet_topup_text_alone_does_not_pair_ordinary_purchase():
    outflow = make_txn(
        id=1,
        platform=Platform.CMB,
        direction=Direction.OUTFLOW,
        amount_cents=10000,
        counterparty="书店",
        description="快捷支付",
    )
    inflow = make_txn(
        id=2,
        platform=Platform.ALIPAY,
        direction=Direction.INFLOW,
        amount_cents=10000,
        counterparty="余额充值",
    )
    assert find_transfer_groups([outflow, inflow]) == []


def test_huabei_repayment_variants_are_transfers():
    for text in ("花呗自动还款", "花呗分期还款", "借呗提前还款"):
        txn = make_txn(
            id=1,
            platform=Platform.CMB,
            direction=Direction.OUTFLOW,
            amount_cents=10000,
            counterparty=text,
        )
        groups = find_transfer_groups([txn])
        assert groups and groups[0].kind == "transfer"
