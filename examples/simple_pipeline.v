// simple_pipeline.v
// A 2-stage pipeline: data_in → [stage1_reg] → [stage2_reg] → data_out
// Latency: data_in → data_out = 2 cycles (exact)
// Latency: data_in → stage1   = 1 cycle  (exact)

module SimplePipeline (
    input  wire        clk,
    input  wire        rst_n,
    input  wire [7:0]  data_in,
    output reg  [7:0]  data_out,
    output reg  [7:0]  stage1
);

    always @(posedge clk or negedge rst_n) begin
        if (!rst_n) begin
            stage1   <= 8'b0;
            data_out <= 8'b0;
        end else begin
            stage1   <= data_in;
            data_out <= stage1;
        end
    end

endmodule
