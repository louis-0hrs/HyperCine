# Copyright (c) 2026 HyperCine Contributors.
# Dual-licensed under the MIT License or Apache License, Version 2.0.
# See LICENSE-MIT and LICENSE-APACHE for details.
"""Rule-level executability check for the documented descale contract (#144).

Test-only and standard-library Python. Nothing here is production code, no
original SDK bytes and no private corpus are read. The rules are transcribed
from the frozen reference source and each one carries the line it came from, so
a later C++ unit is graded against this file instead of against itself.

Frozen source: `upstream/Codec/InvertHorizontalStrip16s.c:1700`
(`InvertHorizontalStripDescale16s`, the Pentium-4 branch) and
`upstream/Codec/spatial.c:22956`/`:23069` (the vertical lowpass pair and its
bottom border). The formulas printed in `docs/NEXT_INVERSE_STAGE_144.md` are
compared against those lines; the one disagreement is pinned by
`DocumentedContract.test_documented_vertical_boundary_disagrees_with_source`.

Terminology follows the contract: F(v,k) = floor(v / 2**k), S(v) = clamp to
signed 16 bits, W(v) = signed low 16 bits of v.
"""

import unittest
from dataclasses import dataclass

INT16_MIN = -32768
INT16_MAX = 32767


def floor_shift(value, shift):
    """F: floor division by 2**shift, also for negative values."""
    return value >> shift


def sat(value):
    """S: clamp to signed 16 bits."""
    if value < INT16_MIN:
        return INT16_MIN
    if value > INT16_MAX:
        return INT16_MAX
    return value


def low16(value):
    """W: signed low 16 bits, no saturation."""
    return ((value + 0x8000) & 0xFFFF) - 0x8000


@dataclass(frozen=True)
class Rules:
    """One named switch per rule, so a mutation can break exactly one rule."""

    rounding: int = 4
    shift: int = 3
    interior: str = 'saturated'
    restore: str = 'saturated_double'
    border: str = 'low16_insert'
    post: str = 'pinned'
    vertical: str = 'source'
    anchor: int = 1


SOURCE = Rules()


def restore_scale(value, rules):
    """The store that restores the doubled scale (:1935)."""
    if rules.restore == 'saturated_double':
        return sat(2 * value)
    if rules.restore == 'none':
        return sat(value)
    raise ValueError(rules.restore)


def horizontal_point(low, high, column, rules=SOURCE):
    """Even output sample (2 * column) of the horizontal descale stage.

    The aligned P4 fast loop shifts the packed input before subtracting,
    giving L[i+1] - L[i-1] in the even lane (:1844-1879, :1956-1988).
    The scalar tail instead computes L[i-1] - L[i+1] in wide ints and
    saturates at the store (:2080-2095).
    """
    before, after = low[column - 1], low[column + 1]
    if rules.interior == 'saturated':
        value = sat(after - before)
        value = sat(value + rules.rounding) >> rules.shift
        value = sat(value + low[column])
        value = sat(value + high[column])
    elif rules.interior == 'wide':
        value = floor_shift(before - after + rules.rounding, rules.shift)
        value = value + low[column] + high[column]
    else:
        raise ValueError(rules.interior)
    return restore_scale(value, rules)


def left_border_points(low, high, rules=SOURCE):
    """Columns 0 and 1: wide border taps, W insert, then doubled (:1762-1795)."""
    even = floor_shift(11 * low[0] - 4 * low[1] + 1 * low[2] + 4, 3) + high[0]
    odd = floor_shift(5 * low[0] + 4 * low[1] - 1 * low[2] + 4, 3) - high[0]
    if rules.border == 'low16_insert':
        return sat(2 * low16(even)), sat(2 * low16(odd))
    if rules.border == 'saturate_insert':
        return sat(2 * sat(even)), sat(2 * sat(odd))
    raise ValueError(rules.border)


def right_border_points(low, high, rules=SOURCE):
    """The last two columns: 5/4/-1 and 11/-4/1 taps, then S(:2118-2155)."""
    even = floor_shift(5 * low[-1] + 4 * low[-2] - 1 * low[-3] + 4, 3)
    odd = floor_shift(11 * low[-1] - 4 * low[-2] + 1 * low[-3] + 4, 3)
    even, odd = even + high[-1], odd - high[-1]
    return sat(even << 1), sat(odd << 1)


def post_column(width, rules=SOURCE):
    """The pinned fast-path extent (:1712, :1729-1730)."""
    last = width - 1
    post = last - (last % 8)
    if post == last:
        post -= 8
    if rules.post == 'pinned':
        return post
    if rules.post == 'width':
        return width
    raise ValueError(rules.post)


def horizontal_even_at(low, high, column):
    """Dispatch an interior coefficient column of the aligned P4 row.

    The fast loop leaves a computed pair for post_column, stores it,
    and advances to post_column + 1 for the scalar tail (:2037-2075).
    """
    width = len(low)
    if width < 16 or width % 8 or len(high) != width:
        raise ValueError('expected matching bands of width >= 16, divisible by 8')
    if not 1 <= column < width - 1:
        raise ValueError('expected an interior coefficient column')
    if column <= post_column(width):
        return horizontal_point(low, high, column)
    return horizontal_point(low, high, column, Rules(interior='wide'))


def vertical_interior_pair(lowlow, highlow, row, rules=SOURCE):
    """The vertical lowpass pair at an interior row (:22956-22980)."""
    if rules.vertical == 'source':
        even = floor_shift(lowlow[row] - lowlow[row + 2] + 4, 3)
        odd = floor_shift(lowlow[row + 2] - lowlow[row] + 4, 3)
        even = (even + lowlow[row + 1] + highlow[row]) >> 1
        odd = (odd + lowlow[row + 1] - highlow[row]) >> 1
    elif rules.vertical == 'documented':
        # docs/NEXT_INVERSE_STAGE_144.md:80-81; kept to pin the difference.
        even = floor_shift(
            lowlow[row] + floor_shift(lowlow[row - 1] - lowlow[row + 1] + 4, 3)
            + highlow[row], 1)
        odd = floor_shift(
            lowlow[row]
            + floor_shift(-lowlow[row - 1] + lowlow[row + 1] + 4, 3)
            - highlow[row], 1)
    else:
        raise ValueError(rules.vertical)
    return sat(even), sat(odd)


def vertical_bottom_pair(lowlow, highlow, rules=SOURCE):
    """The vertical bottom border: anchor h-1, neighbours h-2/h-3 (:23069)."""
    anchor = len(lowlow) - rules.anchor
    even = floor_shift(5 * lowlow[anchor] + 4 * lowlow[anchor - 1]
                       - 1 * lowlow[anchor - 2] + 4, 3)
    even = (even + highlow[anchor]) >> 1
    odd = floor_shift(11 * lowlow[anchor] - 4 * lowlow[anchor - 1]
                      + 1 * lowlow[anchor - 2] + 4, 3)
    odd = (odd - highlow[anchor]) >> 1
    return sat(even), sat(odd)


# Vectors: one per rule, each chosen so that breaking that rule changes the
# value. None of them is an original coefficient sample.
ROUNDING_LOW = [0, 100, 5, 0, 0]
ROUNDING_HIGH = [0, 0, 0, 0, 0]
LIMIT_LOW = [0, -32768, 0, 32767, 0]
LIMIT_HIGH = [0, 0, 0, 0, 0]
BORDER_LOW = [0, -32768, 0]
BORDER_HIGH = [32767, 0, 0]
RAMP_LOW = [100, 300, 900, 2700, 8100]
RAMP_HIGH = [0, 0, 0, 0, 0]


def rounding_point(rules):
    return horizontal_point(ROUNDING_LOW, ROUNDING_HIGH, 2, rules)


def limit_point(rules):
    return horizontal_point(LIMIT_LOW, LIMIT_HIGH, 2, rules)


def border_point(rules):
    return left_border_points(BORDER_LOW, BORDER_HIGH, rules)


def bottom_point(rules):
    return vertical_bottom_pair(RAMP_LOW, RAMP_HIGH, rules)


def vertical_point(rules):
    return vertical_interior_pair(RAMP_LOW, RAMP_HIGH, 1, rules)


MUTATIONS = (
    ('rounding', Rules(rounding=0), rounding_point),
    ('shift', Rules(shift=2), rounding_point),
    ('interior', Rules(interior='wide'), limit_point),
    ('restore', Rules(restore='none'), limit_point),
    ('border', Rules(border='saturate_insert'), border_point),
    ('post', Rules(post='width'), lambda rules: post_column(16, rules)),
    ('anchor', Rules(anchor=2), bottom_point),
    ('vertical', Rules(vertical='documented'), vertical_point),
)


class DocumentedContract(unittest.TestCase):
    def test_published_tail_counterexample_is_positive(self):
        low = [0] * 16
        high = [0] * 16
        low[9] = high[9] = 32767
        # Both formulas saturate here; the next test distinguishes dispatch.
        self.assertEqual(horizontal_even_at(low, high, 9), 32767)

    def test_horizontal_dispatch_at_fast_tail_boundary(self):
        high = [0] * 16

        fast = [0] * 16
        fast[7], fast[9] = INT16_MIN, INT16_MAX
        self.assertEqual(horizontal_even_at(fast, high, 8), 8190)

        tail = [0] * 16
        tail[8], tail[10] = INT16_MAX, INT16_MIN
        self.assertEqual(horizontal_even_at(tail, high, 9), 16384)

    def test_positive_overflow_stays_in_the_int16_lane(self):
        # The fast even lane subtracts L[i-1] from L[i+1]. The +4 must
        # saturate too: removing that clamp gives 8192 instead of 8190.
        low = [0, INT16_MIN, 0, INT16_MAX, 0]
        self.assertEqual(horizontal_point(low, [0] * 5, 2), 8190)

    def test_scale0_short_tail_wrap_is_the_other_sign(self):
        wrapped = sat(low16(32767 + 32767) << 1)
        self.assertEqual(wrapped, -4)
        self.assertLess(wrapped, 0)

    def test_x0_inserts_low16_bits_before_saturated_doubling(self):
        even, _ = left_border_points(BORDER_LOW, BORDER_HIGH)
        self.assertEqual(even, INT16_MIN)
        clamped, _ = left_border_points(BORDER_LOW, BORDER_HIGH,
                                        Rules(border='saturate_insert'))
        self.assertEqual(clamped, INT16_MAX)

    def test_left_border_and_interior_do_not_share_a_rule(self):
        self.assertNotEqual(border_point(SOURCE), limit_point(SOURCE))

    def test_right_border_restores_scale_once(self):
        self.assertEqual(right_border_points([0] * 5, [0, 0, 0, 0, 1000]),
                         (2000, -2000))
        # The border saturates once at the store, it does not wrap to W.
        self.assertEqual(right_border_points([0] * 5, [0, 0, 0, 0, 20000]),
                         (INT16_MAX, INT16_MIN))

    def test_bottom_anchor_is_h1_not_h2(self):
        source = vertical_bottom_pair(RAMP_LOW, RAMP_HIGH)
        self.assertEqual(source, (3150, 4950))
        self.assertNotEqual(source, vertical_bottom_pair(
            RAMP_LOW, RAMP_HIGH, Rules(anchor=2)))
        self.assertNotEqual(source, vertical_interior_pair(
            RAMP_LOW, RAMP_HIGH, len(RAMP_LOW) - 3))

    def test_pinned_post_column(self):
        self.assertEqual(post_column(16), 8)
        self.assertEqual(post_column(24), 16)
        self.assertEqual(post_column(9), 0)
        self.assertNotEqual(post_column(16),
                            post_column(16, Rules(post='width')))

    def test_documented_vertical_boundary_disagrees_with_source(self):
        self.assertEqual(vertical_point(SOURCE), (300, 600))
        documented = vertical_point(Rules(vertical='documented'))
        self.assertEqual(documented, (100, 200))
        self.assertNotEqual(vertical_point(SOURCE),
                            vertical_point(Rules(vertical='documented')))


class RuleFalsifiability(unittest.TestCase):
    def test_every_rule_breaks_its_own_vector(self):
        for name, mutated, vector in MUTATIONS:
            with self.subTest(rule=name):
                self.assertNotEqual(vector(SOURCE), vector(mutated))

    def test_every_mutation_changes_exactly_one_rule(self):
        for name, mutated, _ in MUTATIONS:
            with self.subTest(rule=name):
                changed = [field for field in Rules.__dataclass_fields__
                           if getattr(mutated, field)
                           != getattr(SOURCE, field)]
                self.assertEqual(changed, [name])

    def test_source_rules_are_the_default_of_every_call(self):
        self.assertEqual(Rules(), SOURCE)
        self.assertEqual(MUTATIONS[0][2](Rules()), rounding_point(SOURCE))


if __name__ == '__main__':
    unittest.main()
