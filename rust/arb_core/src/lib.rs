use pyo3::prelude::*;

/// Placeholder for future high-throughput route and sizing calculations.
#[pyfunction]
fn net_profit(input_amount: f64, output_amount: f64, costs: f64) -> PyResult<f64> {
    Ok(output_amount - input_amount - costs)
}

#[pymodule]
fn arb_core(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(net_profit, m)?)?;
    Ok(())
}