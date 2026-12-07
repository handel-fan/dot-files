vim.diagnostic.enable(false)
vim.g.snacks_animate = false

vim.opt.shortmess:append("A")

vim.opt.fillchars = {
	vert = "│",
	horiz = "─",
	horizup = "┴",
	horizdown = "┬",
	vertleft = "┤",
	vertright = "├",
	verthoriz = "┼",
}

local function set_split_highlights()
	vim.api.nvim_set_hl(0, "WinSeparator", {
		fg = "#666666",
		bold = true,
	})
end

set_split_highlights()

vim.api.nvim_create_autocmd("ColorScheme", {
	callback = set_split_highlights,
})
vim.api.nvim_create_autocmd("FileType", {
	pattern = "c",
	callback = function()
		vim.opt_local.tabstop = 4
		vim.opt_local.shiftwidth = 4
		vim.opt_local.softtabstop = 4
		vim.opt_local.expandtab = true
	end,
})

-- FORMAT_ON_INSERT_ENTER
vim.api.nvim_create_autocmd("User", {
  pattern = "VeryLazy",
  once = true,
  callback = function()
    vim.schedule(function()
      vim.api.nvim_clear_autocmds({
        group = "LazyFormat",
        event = "BufWritePre",
      })

      vim.api.nvim_create_autocmd("InsertEnter", {
        group = "LazyFormat",
        desc = "Format on entering Insert mode",
        callback = function(event)
          local buf = event.buf
          local bo = vim.bo[buf]

          if bo.buftype ~= ""
            or not bo.modifiable
            or bo.readonly
            or bo.filetype == "gitcommit"
            or bo.filetype == "gitrebase"
            or bo.filetype == "oil" then
            return
          end

          LazyVim.format({ buf = buf })
        end,
      })
    end)
  end,
})
