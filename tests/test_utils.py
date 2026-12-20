from ape_solidity._utils import get_single_import_lines


def test_get_single_import_lines_handles_indentation_and_non_import_prefixes(tmp_path):
    source = tmp_path / "Contract.sol"
    source.write_text(
        "\n".join(
            [
                "pragma solidity ^0.8.0;",
                'import "./Direct.sol";',
                '    import "./Indented.sol";',
                'import"./NoSpace.sol";',
                'import{Foo} from "./Braces.sol";',
                'import* as Bar from "./Star.sol";',
                "importedValue = 1;",
                "import_helper()",
            ]
        ),
        encoding="utf8",
    )

    imports = set(get_single_import_lines(source))
    assert imports == {
        'import "./Direct.sol";',
        'import "./Indented.sol";',
        'import"./NoSpace.sol";',
        'import{Foo} from "./Braces.sol";',
        'import* as Bar from "./Star.sol";',
    }
