-- ~/.config/nvim/lua/config/autocmds.lua

local group = vim.api.nvim_create_augroup("text_width_80", { clear = true })

local function enable_text_width_80(buf)
	vim.bo[buf].textwidth = 80
	vim.bo[buf].formatoptions = vim.bo[buf].formatoptions .. "t"
	vim.wo.colorcolumn = "80"

	local function paste_and_format(cmd)
		return function()
			vim.cmd("normal! " .. string.char(34) .. vim.v.register .. cmd)
			vim.cmd("normal! `[v`]gw")
		end
	end

	vim.keymap.set("n", "p", paste_and_format("p"), {
		buffer = buf,
		desc = "Paste and wrap to 80",
	})

	vim.keymap.set("n", "P", paste_and_format("P"), {
		buffer = buf,
		desc = "Paste before and wrap to 80",
	})

	vim.keymap.set("n", "<leader>q", "gwip", {
		buffer = buf,
		desc = "Wrap current paragraph to 80",
	})
end

vim.api.nvim_create_autocmd("FileType", {
	group = group,
	pattern = { "text", "markdown" },
	callback = function(event)
		enable_text_width_80(event.buf)
	end,
})
