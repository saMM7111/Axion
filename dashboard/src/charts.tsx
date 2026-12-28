import { useEffect, useRef } from "react";
import { BarChart } from "echarts/charts";
import { GridComponent, TooltipComponent } from "echarts/components";
import { init, use } from "echarts/core";
import type { EChartsType } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";

use([BarChart, GridComponent, TooltipComponent, CanvasRenderer]);

export function Bars({ categories, values, unit, name }: {
  categories: string[];
  values: number[];
  unit: string;
  name: string;
}) {
  const container = useRef<HTMLDivElement>(null);
  const chart = useRef<EChartsType | null>(null);

  useEffect(() => {
    const element = container.current;
    if (!element) return;
    const instance = init(element);
    chart.current = instance;
    const resize = new ResizeObserver(() => instance.resize());
    resize.observe(element);
    return () => {
      resize.disconnect();
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    chart.current?.setOption({
      animationDuration: 250,
      backgroundColor: "transparent",
      grid: { top: 20, left: 18, right: 16, bottom: 12, containLabel: true },
      tooltip: { trigger: "axis", valueFormatter: (value: unknown) => `${value} ${unit}` },
      xAxis: {
        type: "category", data: categories,
        axisLabel: { color: "#abbab7", interval: 0 },
        axisTick: { show: false }, axisLine: { lineStyle: { color: "#344540" } },
      },
      yAxis: {
        type: "value", minInterval: unit === "vehicles" ? 1 : undefined,
        axisLabel: { color: "#abbab7" }, splitLine: { lineStyle: { color: "#2b3936" } },
      },
      series: [{
        type: "bar", data: values, barMaxWidth: 43,
        itemStyle: { color: "#7bdcb0", borderRadius: [4, 4, 0, 0] },
        label: { show: true, position: "top", color: "#deeee7" },
      }],
    });
  }, [categories, values, unit]);

  const summary = categories.map((category, index) => `${category} ${values[index]} ${unit}`).join(", ");
  return <div ref={container} className="chart" role="img" aria-label={`${name}. ${summary}`} />;
}
