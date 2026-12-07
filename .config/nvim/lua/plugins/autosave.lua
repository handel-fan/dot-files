return {
  "okuuva/auto-save.nvim",
  version = "^1.0.0",
  lazy = false,
  opts = {
    enabled = true,
    debounce_delay = 1000,
    trigger_events = {
      immediate_save = {
        "BufLeave",
        "FocusLost",
        "QuitPre",
        "VimSuspend",
      },
      defer_save = {
        "InsertLeave",
        "TextChanged",
      },
      cancel_deferred_save = {
        "InsertEnter",
      },
    },
    condition = function(buf)
      return vim.api.nvim_buf_is_valid(buf)
        and vim.bo[buf].buftype == ""
        and vim.bo[buf].modifiable
        and not vim.bo[buf].readonly
        and vim.api.nvim_buf_get_name(buf) ~= ""
        and vim.bo[buf].filetype ~= "gitcommit"
        and vim.bo[buf].filetype ~= "gitrebase"
        and vim.bo[buf].filetype ~= "oil"
    end,
    noautocmd = false,
    write_all_buffers = false,
  },
}
