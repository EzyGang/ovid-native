use std::io::Cursor;

use calamine::{Ods, Reader, Sheets, Xls, Xlsx, open_workbook_from_rs};
use ovid_native_core::WorkControl;
use pyo3::pyclass;

use crate::documents::archive::open_archive;
use crate::documents::encoding::DetectedEncoding;
use crate::documents::{DocumentError, DocumentFormat, DocumentInput, DocumentsState};

/// The header and a bounded window of the rows of one sheet or CSV file.
#[pyclass(frozen, skip_from_py_object, get_all, name = "NativeDocumentTable")]
#[derive(Clone, Debug, Default, Eq, PartialEq)]
pub(crate) struct Table {
    pub path: String,
    pub format: &'static str,
    pub sheets: Vec<String>,
    pub sheet: Option<String>,
    pub encoding: Option<&'static str>,
    pub header: Vec<String>,
    pub rows: Vec<Vec<String>>,
    pub offset: usize,
    pub total_rows: usize,
    pub total_columns: usize,
    pub columns_truncated: bool,
}

/// Reads the first row as the header and at most `limit` data rows from `offset`.
///
/// XLSX, XLS and ODS read the named sheet or the first sheet. The row and column limits bound the
/// result.
pub(crate) fn read_table(
    state: &DocumentsState,
    path: &str,
    sheet: Option<&str>,
    offset: usize,
    limit: usize,
    control: &WorkControl,
) -> Result<Table, DocumentError> {
    let input = state.read_input(path, control)?;
    let (format, _) = DocumentFormat::detect(&input.path, &input.bytes);
    let limits = state.limits();
    let mut table = Table {
        format: format.name(),
        offset,
        ..Table::default()
    };
    let mut rows = RowCollector::new(offset, limit.min(limits.max_rows), limits.max_columns);
    match format {
        DocumentFormat::Csv => read_csv(&input, &mut table, &mut rows, control)?,
        DocumentFormat::Xlsx | DocumentFormat::Xls | DocumentFormat::Ods => {
            let workbook = open_workbook(&input, format, limits.max_decompressed_bytes)?;
            read_sheet(workbook, &input.path, sheet, &mut table, &mut rows, control)?;
        }
        other => {
            return Err(DocumentError::Format(format!(
                "{} is a {} file, and read_table supports only XLSX, XLS, ODS and CSV",
                input.path,
                other.name()
            )));
        }
    }

    table.path = input.path;
    Ok(rows.finish(table))
}

struct RowCollector {
    offset: usize,
    limit: usize,
    max_columns: usize,
    header: Option<Vec<String>>,
    rows: Vec<Vec<String>>,
    data_rows: usize,
    total_columns: usize,
}

fn read_csv(
    input: &DocumentInput,
    table: &mut Table,
    rows: &mut RowCollector,
    control: &WorkControl,
) -> Result<(), DocumentError> {
    let detected = DetectedEncoding::detect(&input.bytes, control)?;
    let (text, _, _) = detected.decode(&input.bytes, usize::MAX, control)?;
    table.encoding = Some(detected.encoding.name());
    let delimiter = if input.path.to_ascii_lowercase().ends_with(".tsv") {
        b'\t'
    } else {
        b','
    };
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(false)
        .flexible(true)
        .delimiter(delimiter)
        .from_reader(text.as_bytes());
    for (index, record) in reader.records().enumerate() {
        control.checkpoint()?;
        let record = record.map_err(|_| {
            DocumentError::Format(format!(
                "{} has malformed CSV at row {}",
                input.path,
                index + 1
            ))
        })?;
        rows.push(record.iter());
    }

    Ok(())
}

/// Opens a workbook after the ZIP size check of XLSX and ODS containers.
fn open_workbook(
    input: &DocumentInput,
    format: DocumentFormat,
    max_decompressed_bytes: u64,
) -> Result<Sheets<Cursor<&[u8]>>, DocumentError> {
    let unreadable = || {
        DocumentError::Format(format!(
            "{} is not a readable {} workbook",
            input.path,
            format.name()
        ))
    };
    let cursor = Cursor::new(input.bytes.as_slice());
    if format == DocumentFormat::Xls {
        return Ok(Sheets::Xls(
            open_workbook_from_rs::<Xls<_>, _>(cursor).map_err(|_| unreadable())?,
        ));
    }

    open_archive(&input.path, &input.bytes, max_decompressed_bytes)?;
    Ok(match format {
        DocumentFormat::Ods => {
            Sheets::Ods(open_workbook_from_rs::<Ods<_>, _>(cursor).map_err(|_| unreadable())?)
        }
        _ => Sheets::Xlsx(open_workbook_from_rs::<Xlsx<_>, _>(cursor).map_err(|_| unreadable())?),
    })
}

fn read_sheet(
    mut workbook: Sheets<Cursor<&[u8]>>,
    path: &str,
    sheet: Option<&str>,
    table: &mut Table,
    rows: &mut RowCollector,
    control: &WorkControl,
) -> Result<(), DocumentError> {
    control.checkpoint()?;
    let sheets = workbook.sheet_names();
    let name = match sheet {
        Some(name) => sheets.iter().find(|candidate| *candidate == name),
        None => sheets.first(),
    }
    .cloned()
    .ok_or_else(|| {
        let name = sheet.unwrap_or("(first sheet)");
        DocumentError::Format(format!("{path} has no sheet named {name}"))
    })?;
    let range = workbook.worksheet_range(&name).map_err(|_| {
        DocumentError::Format(format!("{path} has an unreadable sheet named {name}"))
    })?;
    for row in range.rows() {
        control.checkpoint()?;
        rows.push(row.iter());
    }

    table.sheets = sheets;
    table.sheet = Some(name);
    Ok(())
}

impl RowCollector {
    fn new(offset: usize, limit: usize, max_columns: usize) -> Self {
        Self {
            offset,
            limit,
            max_columns,
            header: None,
            rows: Vec::new(),
            data_rows: 0,
            total_columns: 0,
        }
    }

    /// Keeps the header and the rows inside the window. Counts every row and column.
    fn push<I, S>(&mut self, cells: I)
    where
        I: Iterator<Item = S>,
        S: ToString,
    {
        let is_header = self.header.is_none();
        let window_end = self.offset.saturating_add(self.limit);
        let keep = is_header || (self.offset..window_end).contains(&self.data_rows);
        let mut values = Vec::new();
        let mut width = 0_usize;
        for cell in cells {
            if keep && width < self.max_columns {
                values.push(cell.to_string());
            }
            width += 1;
        }
        self.total_columns = self.total_columns.max(width);

        if is_header {
            self.header = Some(values);
            return;
        }
        if keep {
            self.rows.push(values);
        }
        self.data_rows += 1;
    }

    fn finish(self, table: Table) -> Table {
        Table {
            header: self.header.unwrap_or_default(),
            rows: self.rows,
            total_rows: self.data_rows,
            total_columns: self.total_columns,
            columns_truncated: self.total_columns > self.max_columns,
            ..table
        }
    }
}
