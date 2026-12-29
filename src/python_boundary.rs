use ovid_native_core::WorkCompletion;
use pyo3::prelude::*;

pub(crate) const fn format_completion(completion: WorkCompletion) -> &'static str {
    match completion {
        WorkCompletion::Complete => "complete",
        WorkCompletion::FileLimitReached => "file_limit_reached",
        WorkCompletion::DeadlineReached => "deadline_reached",
    }
}

pub(crate) fn run_request_operation<C, T, R, E, F>(
    py: Python<'_>,
    context: &C,
    request: &T,
    operation: F,
    map_error: fn(E) -> PyErr,
) -> PyResult<R>
where
    C: Clone + Send,
    T: Clone + Send,
    R: Send,
    E: Send,
    F: FnOnce(&C, T) -> Result<R, E> + Send,
{
    let context = context.clone();
    let request = request.clone();
    py.detach(move || operation(&context, request))
        .map_err(map_error)
}

macro_rules! register_exports {
    ($module:expr, classes [$($class:ty),* $(,)?], functions [$($function:ident),* $(,)?]) => {
        $( $module.add_class::<$class>()?; )*
        $( $module.add_function(pyo3::wrap_pyfunction!($function, $module)?)?; )*
    };
}

/// Creates the Python exceptions of one domain and the conversion of its Rust error.
///
/// Each entry gives an exception, an optional base exception, the variants that it covers, and
/// its arguments. After a semicolon, an entry can use an exception that Python already has.
macro_rules! python_errors {
    (
        $error:ty;
        $( $name:ident $(($base:ty))?: $pattern:pat => $arguments:expr ),* $(,)?
        $(; $existing:ty: $existing_pattern:pat => $existing_arguments:expr )?
    ) => {
        $(pyo3::create_exception!(
            _native,
            $name,
            crate::python_boundary::python_errors!(@base $($base)?)
        );)*

        pub(crate) fn add_exceptions(module: &pyo3::Bound<'_, pyo3::types::PyModule>) -> pyo3::PyResult<()> {
            use pyo3::types::PyModuleMethods;

            $( module.add(stringify!($name), module.py().get_type::<$name>())?; )*
            Ok(())
        }

        pub(crate) fn to_python_error(error: $error) -> pyo3::PyErr {
            match error {
                $( $pattern => $name::new_err($arguments), )*
                $( $existing_pattern => <$existing>::new_err($existing_arguments), )?
            }
        }
    };
    (@base) => { pyo3::exceptions::PyException };
    (@base $base:ty) => { $base };
}

pub(crate) use {python_errors, register_exports};
