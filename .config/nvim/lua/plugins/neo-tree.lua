return {
  {
    "folke/snacks.nvim",
    opts = {
      explorer = { enabled = false },
    },
  },
  {
    "nvim-neo-tree/neo-tree.nvim",
    branch = "main",
    version = false,
    keys = {
      {
        "<leader>e",
        function()
          require("neo-tree.command").execute({
            toggle = true,
            dir = vim.uv.cwd(),
          })
        end,
        desc = "Explorer Neo-tree (cwd)",
      },
      {
        "<leader>E",
        function()
          require("neo-tree.command").execute({
            toggle = true,
            dir = LazyVim.root(),
          })
        end,
        desc = "Explorer Neo-tree (project root)",
      },
    },
    opts = {
      git_status_scope_to_path = true,
      window = {
        mappings = {
          ["d"] = "trash",
          ["u"] = "undo",
          ["U"] = "restore_from_trash",
        },
      },
    },
  },
}
