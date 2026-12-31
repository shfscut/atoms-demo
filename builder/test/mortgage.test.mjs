import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import { transform } from 'esbuild'

const { files } = JSON.parse(fs.readFileSync(new URL('../../examples/mortgage.json', import.meta.url), 'utf8'))
const { code } = await transform(files['/src/mortgage.ts'], { loader: 'ts', format: 'esm' })
const { calculateMortgage, formatMoney } = await import(`data:text/javascript,${encodeURIComponent(code)}`)

test('mortgage_example_matches_its_spec', () => {
  const { annuity, linear } = calculateMortgage({ amountWan: 100, annualRate: 3.6, years: 30 })
  assert.deepEqual([annuity.monthlyPayment, linear.firstPayment, linear.monthlyDecrease], [4546.45, 5777.78, 8.33])
  assert.equal(linear.totalInterest, 541500)
  assert.equal(linear.totalPayment, 1541500)
  assert.ok(Math.abs(annuity.totalInterest - 636721) < 5, `${annuity.totalInterest}`)
  for (const { rows } of [annuity, linear]) {
    assert.equal(Math.round(rows.reduce((sum, r) => sum + r.principal, 0) * 100), 100_000_000)
    assert.equal(rows.at(-1).remaining, 0)
  }
})

test('mortgage_example_without_interest', () => {
  for (let years = 1; years <= 30; years++) {
    const { annuity, linear } = calculateMortgage({ amountWan: 100, annualRate: 0, years })
    for (const plan of [annuity, linear]) {
      assert.equal(formatMoney(plan.totalInterest), '0.00', `${years}`)
      assert.equal(plan.totalPayment, 1_000_000)
    }
  }
})
