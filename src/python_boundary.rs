use ovid_native_core::{Cancellation, WorkCompletion};
use pyo3::prelude::*;

/// The cancellation flag that Python passes to one native operation.
#[pyclass(frozen)]
#[derive(Clone, Debug, Default)]
pub(crate) struct NativeCancellation {
    token: Cancellation,
}

#[pymethods]
impl NativeCancellation {
    #[new]
    fn new() -> Self {
        Self::default()
    }

    fn cancel(&self) {
        self.token.cancel();
    }
}

impl NativeCancellation {
    pub(crate) fn token(&self) -> Cancellation {
        self.token.clone()
    }
}

pub(crate) const fn format_completion(completion: WorkCompletion) -> &'static str {
    match completion {
        WorkCompletion::Complete => "complete",
        WorkCompletion::FileLimitReached => "file_limit_reached",
        WorkCompletion::DeadlineReached => "deadline_reached",
    }
}

macro_rules! register_exports {
    ($module:expr, classes [$($class:ty),* $(,)?], functions [$($function:ident),* $(,)?]) => {
        $( $module.add_class::<$class>()?; )*
        $( $module.add_function(pyo3::wrap_pyfunction!($function, $module)?)?; )*
    };
}

/// Passes each named structure to Python as a tuple of its fields in the given order.
///
/// `_native.pyi` declares the same order. A field can give an expression for its Python value.
macro_rules! native_tuples {
    ($( $name:ident { $( $field:ident $(=> $value:expr)? ),* $(,)? } )*) => {
        $(
            impl<'py> pyo3::IntoPyObject<'py> for $name {
                type Target = pyo3::types::PyTuple;
                type Output = pyo3::Bound<'py, Self::Target>;
                type Error = pyo3::PyErr;

                fn into_pyobject(self, py: pyo3::Python<'py>) -> Result<Self::Output, Self::Error> {
                    let Self { $($field),* } = self;
                    $( $( let $field = $value; )? )*
                    ($( $field, )*).into_pyobject(py)
                }
            }
        )*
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

pub(crate) use {native_tuples, python_errors, register_exports};
