return {
    "svampkorg/moody.nvim",
    lazy = false,
    opts = {
        extend = {
            line_number = true,
            signs = true,
            folds = true,
        },
        recording = {
            enabled = true,
            icon = "● MACRO RECORDING",
            prefix = " [",
            suffix = "]",
            right_padding = 2,
        },
    },
}
