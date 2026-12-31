// Add CsvLocation as a Text parameter pointing to a local CSV or the published HTTPS URL.
let
    Source = if Text.StartsWith(CsvLocation, "https://")
        then Web.Contents(CsvLocation)
        else File.Contents(CsvLocation),
    Csv = Csv.Document(Source, [
        Delimiter = ",",
        Encoding = 65001,
        QuoteStyle = QuoteStyle.Csv
    ]),
    Headers = Table.PromoteHeaders(Csv, [PromoteAllScalars = true]),
    Types = Table.TransformColumnTypes(Headers, {
        {"month", type date},
        {"policy_rate", type number},
        {"policy_change_bp", type number},
        {"usd_cad", type number},
        {"usd_cad_change_pct", type number},
        {"cpi_index", type number},
        {"cpi_yoy_pct", type number},
        {"source_release_date", type date}
    }, "en-US")
in
    Types
